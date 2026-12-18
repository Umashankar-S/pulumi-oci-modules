"""Deploy one private OKE cluster using a dedicated prefix in an existing private OCI bucket."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
from secrets import token_urlsafe
import shlex
import shutil
import subprocess
import sys
from tempfile import mkdtemp
from urllib.parse import urlencode

FIXTURE = Path(__file__).resolve().parent
SUITE = FIXTURE.parents[1]
PROJECT = SUITE.parents[1] / "oci-modules"
sys.path.insert(0, str(SUITE))
from run_eval import CASE_CATALOG, Run, one_run, save_json

STACK = "module-oke-state-eval"
REGION = "us-ashburn-1"
CASE_ID = "object-storage-state"
ALLOWED_TYPES = {
    "pulumi:pulumi:Stack", "pulumi:providers:oci",
    "oci-modules:containerengine:Oke", "oci-modules:network:Vcn", "oci-modules:network:NetworkSecurityGroups",
    "oci:Core/vcn:Vcn", "oci:Core/serviceGateway:ServiceGateway", "oci:Core/routeTable:RouteTable",
    "oci:Core/securityList:SecurityList", "oci:Core/subnet:Subnet", "oci:Core/networkSecurityGroup:NetworkSecurityGroup",
    "oci:Core/networkSecurityGroupSecurityRule:NetworkSecurityGroupSecurityRule",
    "oci:ContainerEngine/cluster:Cluster", "oci:ContainerEngine/nodePool:NodePool",
}


def command(run, label, argv, *, env=None, cwd=PROJECT, json_output=False):
    filename = f"{len(run.record['commands']) + 1:02d}-{label}.txt"
    if json_output:
        result = subprocess.run(argv, cwd=cwd, env=env, text=True, capture_output=True, timeout=90, check=False)
        (run.directory / filename).write_text(result.stdout, encoding="utf-8")
        if result.stderr:
            (run.directory / f"{Path(filename).stem}-stderr.txt").write_text(result.stderr, encoding="utf-8")
        code = result.returncode
    else:
        code = capture_transcript(run.directory / filename, argv, env=env, cwd=cwd)
    entry = {"id": label, "command": shlex.join(argv), "code": code, "file": filename}
    if label in {"pulumi-preview", "pulumi-up"}:
        entry["excerpt"] = "tail"
    run.record["commands"].append(entry)
    if code:
        raise RuntimeError(f"{label} exited with code {code}. See {filename}.")
    print(f"{label}: {filename}", flush=True)
    return filename


def capture_transcript(path, argv, *, env, cwd):
    with path.open("w", encoding="utf-8") as output:
        process = subprocess.Popen(argv, cwd=cwd, env=env, text=True,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        with process:
            for line in process.stdout:
                output.write(line)
                output.flush()
            return process.wait()


def inventory(command_line, cwd, env):
    result = subprocess.run(command_line, cwd=cwd, env=env, text=True, capture_output=True, check=False, timeout=60)
    if result.returncode:
        raise RuntimeError("Could not verify the prior eval stacks. Inspect their local backend before continuing.")
    return json.loads(result.stdout)


def check_previous_stacks(pulumi):
    env = dict(os.environ, PULUMI_BACKEND_URL="file://~")
    for cwd, stack in [
        (PROJECT, "module-oke"),
        (SUITE / "fixtures/public-api-clients", "public-api-clients"),
        (SUITE / "fixtures/native-dual-stack-probe", "dual-stack-probe"),
    ]:
        for item in inventory([pulumi, "stack", "ls", "--json", "--non-interactive"], cwd, env):
            if item["name"] == stack and item["resourceCount"]:
                raise RuntimeError(f"Previous eval stack {stack} still contains resources.")


def read_oci(run, label, *args, region):
    filename = command(run, label, ["oci", *args, "--region", region, "--output", "json",
                                    "--connection-timeout", "5", "--read-timeout", "20", "--no-retry"])
    output = (run.directory / filename).read_text()
    result = json.loads(output) if output.strip() else {}
    if args[:3] == ("os", "object", "list"):
        return result.get("data", []), filename
    return result["data"], filename


def verify_plan(path, compartment):
    entries = json.loads(path.read_text())["resourcePlans"]
    clusters = pools = 0
    for urn, entry in entries.items():
        kind = urn.split("::")[-2].split("$")[-1]
        if kind not in ALLOWED_TYPES or set(entry["steps"]) - {"create", "same"}:
            raise RuntimeError(f"Unexpected resource or operation in the preview for {urn}.")
        props = entry.get("goal", {}).get("inputDiff", {}).get("adds", {})
        if props.get("compartmentId", compartment) != compartment:
            raise RuntimeError(f"Unexpected target compartment for {urn}.")
        if kind == "oci:ContainerEngine/cluster:Cluster":
            clusters += 1
            if props["endpointConfig"]["isPublicIpEnabled"] or props["kubernetesVersion"] != "v1.36.1":
                raise RuntimeError("The preview must use a private Kubernetes v1.36.1 endpoint.")
        if kind == "oci:ContainerEngine/nodePool:NodePool":
            pools += 1
    if clusters != 1 or pools != 1:
        raise RuntimeError("Expected exactly one new OKE cluster and one managed pool.")
    return len(entries)


def config_inputs(run, args):
    deployment = run.directory / "deployment-input.yaml"
    shutil.copyfile(SUITE / CASE_CATALOG[CASE_ID]["deployment_input"], deployment)
    run.record["deployment_input"] = {
        "filename": deployment.name, "sha256": sha256(deployment.read_bytes()).hexdigest(),
    }
    config_path = run.directory / f"Pulumi.{STACK}.yaml"
    save_json(config_path, {"config": {"oci:region": REGION,
                                      "oci-reusable-modules:compartmentId": args.compartment,
                                      "oci-reusable-modules:okeInputFile": str(deployment)}})
    return config_path


def backend_environment(backend, profile):
    env = dict(os.environ, AWS_PROFILE=profile, PULUMI_BACKEND_URL=backend)
    for variable in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "PULUMI_CONFIG_PASSPHRASE"):
        env.pop(variable, None)
    return env


def state_backend(run, args, prefix):
    namespace, _ = read_oci(run, "object-storage-namespace", "os", "ns", "get", region=args.bucket_region)
    bucket, bucket_file = read_oci(run, "existing-bucket", "os", "bucket", "get", "--namespace-name", namespace,
                                  "--bucket-name", args.bucket, region=args.bucket_region)
    if bucket["public-access-type"] != "NoPublicAccess":
        raise RuntimeError("The existing bucket must be private.")
    checkpoint_prefix = f"{prefix}/.pulumi/stacks/"
    objects, initial = read_oci(run, "checkpoint-before", "os", "object", "list", "--namespace-name", namespace,
                                "--bucket-name", args.bucket, "--prefix", checkpoint_prefix, "--fields", "name,size",
                                "--all", region=args.bucket_region)
    if objects:
        raise RuntimeError("The isolated state prefix already contains checkpoints.")
    query = urlencode({"region": args.bucket_region,
                       "endpoint": f"{namespace}.compat.objectstorage.{args.bucket_region}.oci.customer-oci.com",
                       "s3ForcePathStyle": "true"})
    backend = f"s3://{args.bucket}/{prefix}?{query}"
    return backend, namespace, checkpoint_prefix, bucket_file, initial


def deploy(run, args, pulumi, runs):
    prefix = f"pulumi-oke-evals/{run.directory.name}"
    backend, namespace, checkpoint_prefix, bucket_file, initial = state_backend(run, args, prefix)
    env = backend_environment(backend, args.aws_profile)
    remote = [pulumi, "--non-interactive"]
    identity = command(run, "pulumi-backend", [*remote, "whoami", "--verbose"], env=env)
    if f"s3://{args.bucket}/{prefix}" not in (run.directory / identity).read_text():
        raise RuntimeError("Pulumi is not using the isolated Object Storage backend.")
    if args.preflight:
        listed = command(run, "pulumi-backend-list", [*remote, "stack", "ls", "--json"], env=env)
        run.check("backend-read", "Confirm that the configured profile can read the isolated remote backend.",
                  "Pulumi listed stacks successfully against the configured private bucket.",
                  True, evidence=[bucket_file, initial, identity, listed])
        return
    passphrase = runs / f"{run.directory.name}.passphrase"
    with passphrase.open("x", encoding="utf-8") as stream:
        stream.write(token_urlsafe(32) + "\n")
    env["PULUMI_CONFIG_PASSPHRASE_FILE"] = str(passphrase)
    save_json(run.directory / "backend.json", {"backend_url": backend, "stack": STACK, "bucket": args.bucket,
                                              "namespace": namespace, "bucket_region": args.bucket_region,
                                              "checkpoint_prefix": checkpoint_prefix})
    print(f"Archived evidence directory {run.directory}", flush=True)

    command(run, "pulumi-stack-init", [*remote, "stack", "init", STACK, "--secrets-provider", "passphrase",
                                     "--no-select"], env=env)
    config = config_inputs(run, args)
    plan = run.directory / "preview-plan.json"
    common = ["--stack", STACK, "--config-file", str(config), "--color", "never", "--suppress-progress"]
    preview = command(run, "pulumi-preview", [*remote, "preview", *common, "--diff", "--save-plan", str(plan)], env=env)
    count = verify_plan(plan, args.compartment)
    run.check("preview", "Plan only the eval-owned OKE and network resources.",
              f"Reviewed {count} planned entries with one private cluster and one managed pool.", True, evidence=[preview])

    updated = command(run, "pulumi-up", [*remote, "up", *common, "--plan", str(plan), "--yes", "--suppress-outputs"], env=env)
    run.check("apply", "Apply the reviewed preview against the OCI Object Storage backend.",
              "Pulumi applied the saved plan successfully.", True, evidence=[updated])

    verify_deployment(run, args, remote, env, namespace, checkpoint_prefix, [bucket_file, initial, identity])


def verify_deployment(run, args, remote, env, namespace, checkpoint_prefix, backend_evidence):
    outputs = command(run, "pulumi-stack-output", [*remote, "stack", "output", "--stack", STACK,
                                                    "--json", "--color", "never"], env=env, json_output=True)
    actual = json.loads((run.directory / outputs).read_text())["oke"]
    cluster, cluster_file = read_oci(run, "oke-cluster", "ce", "cluster", "get", "--cluster-id",
                                     actual["cluster_id"], region=REGION)
    pool, pool_file = read_oci(run, "oke-node-pool", "ce", "node-pool", "get", "--node-pool-id",
                              actual["node_pool_ids"]["system"], region=REGION)
    active = (cluster["lifecycle-state"] == "ACTIVE" and cluster["kubernetes-version"] == "v1.36.1"
              and not cluster["endpoint-config"]["is-public-ip-enabled"] and pool["lifecycle-state"] == "ACTIVE"
              and pool["cluster-id"] == actual["cluster_id"])
    run.check("stack-output", "Read stack outputs from Object Storage and confirm the deployed cluster and pool in OCI.",
              f"OCI returned cluster {cluster['lifecycle-state']}, Kubernetes {cluster['kubernetes-version']}, "
              f"and managed pool {pool['lifecycle-state']}.",
              active, evidence=[outputs, cluster_file, pool_file])

    objects, checkpoint = read_oci(run, "checkpoint-after", "os", "object", "list", "--namespace-name", namespace,
                                   "--bucket-name", args.bucket, "--prefix", checkpoint_prefix, "--fields", "name,size",
                                   "--all", region=args.bucket_region)
    names = [obj["name"] for obj in objects if obj["name"].endswith(f"/{STACK}.json") and obj["size"] > 0]
    run.check("remote-checkpoint", "Store the stack checkpoint under the dedicated prefix of the existing private bucket.",
              f"OCI listed {len(names)} matching nonempty checkpoint object(s).", len(names) == 1,
              evidence=[*backend_evidence, checkpoint])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--bucket-region", required=True)
    parser.add_argument("--aws-profile", required=True)
    parser.add_argument("--compartment", required=True, help="OCI compartment for the eval cluster and VCN")
    parser.add_argument("--preflight", action="store_true", help="Check bucket and backend access before deploying")
    parser.add_argument("--wait-lock", action="store_true", help="Wait for the previous eval to release the lock")
    args = parser.parse_args()
    os.umask(0o077)
    pulumi = shutil.which("pulumi") or str(Path.home() / ".pulumi/bin/pulumi")
    with one_run(Path.home() / ".cache/oke-eval/eval.lock", args.wait_lock):
        runs = SUITE / "runs"
        runs.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not args.preflight:
            check_previous_stacks(pulumi)
            for prior in runs.glob("*-object-storage-state-*/backend.json"):
                if not any(prior.parent.glob("*-pulumi-up.txt")):
                    continue
                previous_url = json.loads(prior.read_text())["backend_url"]
                env = backend_environment(previous_url, args.aws_profile)
                stacks = inventory([pulumi, "stack", "ls", "--json", "--non-interactive"], PROJECT, env)
                if any(item["name"] == STACK and item["resourceCount"] for item in stacks):
                    raise RuntimeError(f"A previous remote eval stack is active. See {prior}.")
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        directory = Path(mkdtemp(prefix=f"{timestamp}-object-storage-state-", dir=runs)).resolve()
        args.case, args.region, args.stack = CASE_ID, REGION, STACK
        run = Run(args, directory, CASE_CATALOG[CASE_ID]["description"])
        try:
            deploy(run, args, pulumi, runs)
        except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError) as error:
            run.check("evaluation-incomplete", "Complete the remote state and deployment checks.",
                      str(error), False, status="BLOCKED", evidence=[item["file"] for item in run.record["commands"][-1:]])
        status = run.finish()
        print(f"{status}  {directory / 'evidence.docx'}")
        return {"PASS": 0, "FAIL": 1, "BLOCKED": 2}[status]


if __name__ == "__main__":
    sys.exit(main())
