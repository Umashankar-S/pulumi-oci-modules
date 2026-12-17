"""Short-lived OCI Bastion port forwarding for the OKE API probe."""

from contextlib import contextmanager
from ipaddress import IPv4Address
from pathlib import Path
import re
import socket
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.parse import urlsplit


class BastionError(RuntimeError):
    pass


@contextmanager
def api_tunnel(run, cluster):
    endpoint = (cluster.get("endpoints") or {}).get("private-endpoint")
    if not endpoint:
        raise BastionError("OCI did not report a private IPv4 endpoint.")
    parsed = urlsplit(endpoint if "://" in endpoint else f"https://{endpoint}")
    target = str(IPv4Address(parsed.hostname))
    port = parsed.port or 6443
    session_id, connection = None, None
    with TemporaryDirectory(prefix="oke-bastion-") as directory:
        scratch = Path(directory)
        key = scratch / "session-key"
        kubeconfig = scratch / "kubeconfig"
        label = f"oke-eval-{run.directory.name.split('-')[-1]}"
        try:
            run.command("bastion-keygen", ["ssh-keygen", "-q", "-t", "rsa", "-b", "3072", "-N", "", "-f", str(key)],
                        mode="text")
            returned = run.resource(
                "bastion-session-create", "bastion", "session", "create-port-forwarding", "--bastion-id",
                run.args.bastion_id, "--display-name", label, "--target-private-ip", target,
                "--target-port", str(port), "--session-ttl", "1800", "--ssh-public-key-file", str(key.with_suffix(".pub")),
                "--no-retry",
            )
            session_id = returned["id"]
            if not re.fullmatch(r"ocid1\.bastionsession\.[a-z0-9.-]+", session_id):
                raise BastionError("OCI returned an unexpected Bastion session ID.")
            deadline = monotonic() + 125
            while True:
                session = run.resource("bastion-session-state", "bastion", "session", "get", "--session-id", session_id)
                state = session.get("lifecycle-state")
                if state == "ACTIVE":
                    break
                if state in {"FAILED", "DELETED", "DELETING"} or monotonic() >= deadline:
                    raise BastionError(f"The session did not become active. Last state {state}.")
                sleep(7)
            metadata = session.get("ssh-metadata") or {}
            match = re.search(rf"{re.escape(session_id)}@(host\.bastion\.[a-z0-9.-]+)",
                              metadata.get("command", ""))
            if not match:
                raise BastionError("OCI did not return an expected Bastion SSH hostname.")
            with socket.socket() as reservation:
                reservation.bind(("127.0.0.1", 0))
                local_port = reservation.getsockname()[1]
            ssh = [
                "ssh", "-N", "-i", str(key), "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes",
                "-o", "StrictHostKeyChecking=yes", "-o", "ExitOnForwardFailure=yes", "-o", "ConnectTimeout=10",
                "-L", f"127.0.0.1:{local_port}:{target}:{port}", f"{session_id}@{match.group(1)}",
            ]
            with (run.directory / "bastion-ssh.txt").open("w", encoding="utf-8") as log:
                connection = subprocess.Popen(ssh, stdout=log, stderr=subprocess.STDOUT)
                until = monotonic() + 15
                while monotonic() < until and connection.poll() is None:
                    try:
                        with socket.create_connection(("127.0.0.1", local_port), timeout=1):
                            break
                    except OSError:
                        sleep(0.5)
                else:
                    raise BastionError("The local tunnel failed. Check bastion-ssh.txt and the trusted SSH host key.")
                if run.args.kubeconfig:
                    kubeconfig = run.args.kubeconfig
                else:
                    profile = ["--profile", run.args.profile, "--with-auth-context"] if run.args.profile else []
                    run.command("bastion-kubeconfig", [
                        "oci", "ce", "cluster", "create-kubeconfig", "--cluster-id", cluster["id"], "--region",
                        run.args.region, "--token-version", "2.0.0", "--kube-endpoint", "PRIVATE_ENDPOINT",
                        "--file", str(kubeconfig), *profile,
                    ], mode="text")
                yield ["--server", f"https://127.0.0.1:{local_port}", "--tls-server-name", target,
                       "--insecure-skip-tls-verify=false"], kubeconfig
        except (OSError, ValueError) as error:
            raise BastionError(str(error)) from error
        finally:
            if connection is not None:
                if connection.poll() is None:
                    connection.terminate()
                try:
                    connection.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    connection.kill()
                    connection.wait()
            if session_id:
                try:
                    run.oci("bastion-session-delete", "bastion", "session", "delete", "--session-id", session_id,
                            "--force", "--wait-for-state", "SUCCEEDED", "--max-wait-seconds", "30",
                            "--wait-interval-seconds", "3", mode="text")
                except Exception as error:
                    run.check("bastion-cleanup", "OCI confirms deletion of the eval's Bastion session.",
                              f"Deletion could not be verified for {session_id}. Check its status in OCI. {error}",
                              False, status="BLOCKED")
