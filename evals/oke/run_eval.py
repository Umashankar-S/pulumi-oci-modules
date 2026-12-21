#!/usr/bin/env python3
"""Run one post-deployment OKE acceptance case and save the evidence."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
from hashlib import sha256
import ipaddress
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile

if __package__:
    from .bastion import BastionError, api_tunnel
    from .report import write_report
else:
    from bastion import BastionError, api_tunnel
    from report import write_report

HERE = Path(__file__).resolve().parent
CASE_CATALOG = json.loads((HERE / "cases.json").read_text())
CASES = {case_id: case for case_id, case in CASE_CATALOG.items() if "runner" not in case}
SAFE_ID = re.compile(r"^[A-Za-z0-9_-]+$")
HIDDEN_KEYS = {"node-metadata", "metadata", "extended-metadata", "user-data", "user_data",
               "token", "access-token", "private-key", "client-secret", "ssh-metadata", "password", "credentials"}


class Blocked(Exception):
    """The available evidence cannot establish this check."""


def now():
    return datetime.now(timezone.utc)


def clean(value):
    if isinstance(value, list):
        return [clean(item) for item in value]
    if isinstance(value, dict):
        return {key: ("[redacted]" if key.lower() in HIDDEN_KEYS else clean(item))
                for key, item in value.items()}
    return value


def save_json(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


@contextmanager
def one_run(path, wait=False, *, project="OKE"):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with path.open("a", encoding="utf-8") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except BlockingIOError as error:
            raise Blocked(f"Another {project} eval holds the lock at {path}") from error
        yield


class Run:
    def __init__(self, args, directory, description):
        self.args, self.directory = args, directory
        self.record = {
            "case": args.case, "description": description, "region": args.region, "stack": args.stack,
            "started": now().isoformat(), "checks": [], "commands": [],
        }

    def command(self, label, argv, *, mode="json", log=True, cwd=None, timeout=50, env=None):
        index = len(self.record["commands"]) + 1
        filename = f"{index:02d}-{label}.{'json' if mode == 'json' else 'txt'}"
        output, code = "", 1
        value = None
        try:
            result = subprocess.run(argv, text=True, capture_output=True, check=False, cwd=cwd, timeout=timeout,
                                    env={**os.environ, **env} if env else None)
            code = result.returncode
            if code:
                # Avoid persisting arbitrary stderr or credential helper output.
                output = f"Command returned exit status {code}."
                match = re.search(r'"code"\s*:\s*"([a-zA-Z0-9_-]+)"', result.stderr)
                if match:
                    output += f" OCI error code {match[1]}."
            elif mode == "json":
                value = json.loads(result.stdout)
                output = json.dumps(clean(value), indent=2, sort_keys=True)
            elif log:
                value = output = result.stdout
        except (FileNotFoundError, subprocess.TimeoutExpired, json.JSONDecodeError) as error:
            output = f"{type(error).__name__} while invoking {argv[0]}."
            code = 1
        if log:
            (self.directory / filename).write_text(output + "\n", encoding="utf-8")
            self.record["commands"].append({"id": label, "command": shlex.join(argv), "code": code, "file": filename})
        if code:
            raise Blocked(f"{label}: {output}")
        return value

    def oci(self, label, *argv, **options):
        profile = ["--profile", self.args.profile] if self.args.profile else []
        return self.command(label, ["oci", *argv, "--region", self.args.region, *profile, "--output", "json"], **options)

    def resource(self, label, *argv):
        return self.oci(label, *argv)["data"]

    def check(self, key, expected, actual, passed, *, status=None, screenshots=None, evidence=None):
        command_count = len(self.record["commands"])
        links = evidence if evidence is not None else (
            [self.record["commands"][command_count - 1]["file"]] if command_count else []
        )
        self.record["checks"].append({
            "id": key, "expected": expected, "observed": actual,
            "status": status or ("PASS" if passed else "FAIL"), "evidence": links,
            "screenshots": screenshots or [],
        })

    def compare(self, key, actual, expected, evidence=None):
        self.check(key, f"Expected {json.dumps(expected, sort_keys=True)}.",
                   f"Observed {json.dumps(actual, sort_keys=True)}.", actual == expected, evidence=evidence)

    def finish(self, *, project="OKE"):
        statuses = {entry["status"] for entry in self.record["checks"]}
        self.record["status"] = "FAIL" if "FAIL" in statuses else ("BLOCKED" if "BLOCKED" in statuses else "PASS")
        self.record["completed"] = now().isoformat()
        save_json(self.directory / "result.json", self.record)
        write_report(self.directory, self.record, project=project)
        return self.record["status"]


def baseline_snapshot(run, vcn_id, subnet_ids, reused_groups):
    vcn = run.resource("baseline-vcn", "network", "vcn", "get", "--vcn-id", vcn_id)
    subnets, routes, lists, groups = {}, {}, {}, {}
    for key, subnet_id in sorted(subnet_ids.items()):
        subnet = run.resource(f"snapshot-subnet-{key}", "network", "subnet", "get", "--subnet-id", subnet_id)
        subnets[key] = {field: subnet.get(field) for field in ("id", "vcn-id", "compartment-id", "cidr-block",
                                                               "route-table-id", "security-list-ids")}
        subnets[key]["security-list-ids"] = sorted(subnets[key]["security-list-ids"] or [])
        route_id = subnet["route-table-id"]
        if route_id not in routes:
            table = run.resource(f"snapshot-route-{key}", "network", "route-table", "get", "--rt-id", route_id)
            routes[route_id] = sorted(table.get("route-rules") or [], key=lambda rule: json.dumps(rule, sort_keys=True))
        for sl_id in subnet.get("security-list-ids") or []:
            if sl_id not in lists:
                security = run.resource(f"snapshot-security-{len(lists)+1}", "network", "security-list", "get",
                                        "--security-list-id", sl_id)
                lists[sl_id] = {
                    kind: sorted(security.get(kind) or [], key=lambda rule: json.dumps(rule, sort_keys=True))
                    for kind in ("ingress-security-rules", "egress-security-rules")
                }
    for role, nsg_id in sorted(reused_groups.items()):
        group = run.resource(f"snapshot-nsg-{role}", "network", "nsg", "get", "--nsg-id", nsg_id)
        rules = nsg_rules(run, f"snapshot-rules-{role}", nsg_id)
        groups[role] = {"id": group["id"], "vcn-id": group["vcn-id"],
                        "rules": sorted(rules, key=lambda entry: entry["id"])}
    return {"region": run.args.region, "vcn_id": vcn["id"], "subnets": subnets, "routes": routes,
            "security_lists": lists, "reused_groups": groups}


def require_id(value, kind):
    if not isinstance(value, str) or not re.fullmatch(rf"ocid1\.{kind}\.[a-z0-9.-]+", value):
        raise Blocked(f"Expected an OCI {kind} OCID.")
    return value


def role_ids(values, kind):
    if any(not SAFE_ID.fullmatch(key) for key in values):
        raise Blocked("Role names must contain letters, digits, underscore or dash.")
    return {key: require_id(value, kind) for key, value in values.items()}


def nsg_rules(run, label, nsg_id):
    return run.resource(label, "network", "nsg", "rules", "list", "--nsg-id", nsg_id, "--all")


def port_sources(rules, port):
    sources = []
    for rule in rules:
        if rule.get("direction") != "INGRESS" or rule.get("protocol") not in {"all", "6"}:
            continue
        ports = (rule.get("tcp-options") or {}).get("destination-port-range")
        if rule["protocol"] == "all" or not ports or ports["min"] <= port <= ports["max"]:
            if rule.get("source-type") == "CIDR_BLOCK":
                sources.append(rule["source"])
    return sorted(set(sources))


def dual_stack_addressing(run, cluster, cluster_id):
    endpoints = cluster.get("endpoints") or {}
    families = (cluster.get("options") or {}).get("ip-families")
    endpoint = endpoints.get("ipv6-endpoint") or endpoints.get("ipv6endpoint")
    if families and endpoint:
        return families, endpoint
    # Some OCI CLI versions omit newer fields when serializing the cluster model.
    region = run.args.region
    if not cluster_id.startswith("ocid1.cluster.oc1.") or not re.fullmatch(r"[a-z]{2}(?:-[a-z0-9]+)+-\d+", region):
        raise Blocked("Use an OCI CLI that exposes dual-stack fields for this region.")
    uri = f"https://containerengine.{region}.oraclecloud.com/20180222/clusters/{cluster_id}"
    data = run.resource("cluster-raw-addressing", "raw-request", "--http-method", "GET", "--target-uri", uri)
    if isinstance(data, str):
        data = json.loads(data)
    if not isinstance(data, dict) or data.get("id") != cluster_id:
        raise Blocked("The raw OCI response did not identify the selected cluster.")
    return (data.get("options") or {}).get("ipFamilies"), (data.get("endpoints") or {}).get("ipv6Endpoint")


def live_checks(run, case, inputs, outputs):
    cluster_id = require_id(outputs["cluster_id"], "cluster")
    cluster = run.resource("cluster", "ce", "cluster", "get", "--cluster-id", cluster_id)
    cluster_evidence = [run.record["commands"][-1]["file"]] if run.record["commands"] else []
    run.compare("cluster-active", cluster["lifecycle-state"], "ACTIVE")
    for config, field in (("cluster_name", "name"), ("kubernetes_version", "kubernetes-version"),
                          ("cluster_compartment_id", "compartment-id")):
        if config in inputs:
            run.compare(config.replace("_", "-"), cluster.get(field), inputs[config])
    run.compare("cluster-vcn", cluster.get("vcn-id"), outputs["vcn_id"])
    if inputs.get("verify_no_internet_gateway"):
        vcn_id = require_id(outputs["vcn_id"], "vcn")
        vcn = run.resource("gateway-check-vcn", "network", "vcn", "get", "--vcn-id", vcn_id)
        compartment = require_id(vcn.get("compartment-id"), "compartment")
        # Some CLI versions return no stdout for an empty successful list.
        inventory = run.oci("vcn-internet-gateways", "network", "internet-gateway", "list",
                            "--compartment-id", compartment, "--vcn-id", vcn_id, "--all", mode="text")
        gateways = json.loads(inventory)["data"] if inventory.strip() else []
        run.compare("vcn-internet-gateways", [gateway["id"] for gateway in (gateways or [])], [])
    if "tier" in case or "tier" in inputs:
        run.compare("cluster-tier", cluster.get("type"), case.get("tier", inputs.get("tier")))
    if "cni" in case or "cni" in inputs:
        actual = sorted({option["cni-type"] for option in cluster.get("cluster-pod-network-options") or []})
        run.compare("cluster-cni", actual, [case.get("cni", inputs.get("cni"))])
    if run.args.case == "native-dual-stack":
        families, ipv6_endpoint = dual_stack_addressing(run, cluster, cluster_id)
        run.compare("ip-families", families or ["IPv4"], case["families"])
        run.check("api-ipv6-endpoint", "OCI returns a Kubernetes IPv6 endpoint.", str(ipv6_endpoint), bool(ipv6_endpoint))
    elif "families" in case:
        run.compare("ip-families", (cluster.get("options") or {}).get("ip-families") or ["IPv4"], case["families"])
    endpoint = cluster.get("endpoint-config") or {}
    if "public_api" in case:
        run.compare("public-api-assignment", endpoint.get("is-public-ip-enabled"), case["public_api"])

    subnets = role_ids(outputs["subnet_ids"], "subnet")
    groups = role_ids(outputs["nsg_ids"], "networksecuritygroup")
    for role in case["required_roles"]:
        run.check(f"role-{role}", "The role has a subnet and a network security group.",
                  f"Subnet {subnets.get(role)}. NSG {groups.get(role)}.", role in subnets and role in groups)
    expected_role_visibility = {}
    if run.args.case == "flannel-private-ipv4":
        expected_role_visibility.update(api=True, workers=True)
        run.check("flannel-overlay-only", "Flannel uses the overlay for pods.",
                  f"Exported subnet keys {sorted(subnets)}. NSG keys {sorted(groups)}.",
                  "pods" not in subnets and "pods" not in groups)
    elif run.args.case == "native-dual-stack":
        expected_role_visibility.update(api=False, workers=False, pods=False)
    elif run.args.case == "public-api-allowlist":
        expected_role_visibility["api"] = False
    if run.args.case == "private-operator-services":
        expected_role_visibility.update(operator=True, internal_lb=True, public_lb=False)
    if inputs.get("verify_private_vm"):
        expected_role_visibility["operator"] = True
    if inputs.get("verify_private_workers"):
        expected_role_visibility["workers"] = True

    for role, subnet_id in sorted(subnets.items()):
        subnet = run.resource(f"subnet-{role}", "network", "subnet", "get", "--subnet-id", subnet_id)
        run.compare(f"{role}-subnet-vcn", subnet.get("vcn-id"), outputs["vcn_id"])
        if role in expected_role_visibility:
            prohibits_public = subnet.get("prohibit-public-ip-on-vnic")
            if prohibits_public is None:
                prohibits_public = subnet.get("prohibit-internet-ingress")
            run.compare(f"{role}-prohibits-public-ip", prohibits_public, expected_role_visibility[role])
        if run.args.case == "native-dual-stack" and role in expected_role_visibility:
            prefixes = subnet.get("ipv6-cidr-blocks") or subnet.get("ipv6cidr-blocks") or subnet.get("ipv6-cidr-block")
            run.check(f"{role}-dual-stack", "The subnet provides IPv4 and IPv6 prefixes.",
                      f"IPv4 {subnet.get('cidr-block')}. IPv6 {prefixes}.", bool(subnet.get("cidr-block") and prefixes))
    for role, nsg_id in sorted(groups.items()):
        group = run.resource(f"nsg-{role}", "network", "nsg", "get", "--nsg-id", nsg_id)
        run.compare(f"{role}-nsg-vcn", group.get("vcn-id"), outputs["vcn_id"])
    if "api" in subnets and "api" in groups:
        run.compare("api-subnet-attachment", endpoint.get("subnet-id"), subnets["api"], evidence=cluster_evidence)
        run.check("api-nsg-attachment", f"The API has NSG {groups['api']}.",
                  json.dumps(endpoint.get("nsg-ids")), groups["api"] in (endpoint.get("nsg-ids") or []),
                  evidence=cluster_evidence)

    if run.args.case in {"public-api-allowlist", "native-dual-stack"} and "api" in groups:
        cidrs = inputs.get("api_client_cidrs") or []
        if not cidrs:
            run.check("api-client-rules", "Supply the expected API client CIDRs in api_client_cidrs.",
                      "The case inputs omitted the CIDRs.", False, status="BLOCKED")
        else:
            expected = sorted({str(ipaddress.ip_network(cidr)) for cidr in cidrs})
            actual = sorted({str(ipaddress.ip_network(cidr)) for cidr in port_sources(
                nsg_rules(run, "api-nsg-rules", groups["api"]), 6443,
            )})
            run.compare("api-client-rules", actual, expected)

    pools = {}
    for key, pool_id in sorted(role_ids(outputs["node_pool_ids"], "nodepool").items()):
        pool = run.resource(f"pool-{key}", "ce", "node-pool", "get", "--node-pool-id", pool_id)
        pools[key] = pool
        run.compare(f"{key}-pool-cluster", pool.get("cluster-id"), cluster_id)
        run.compare(f"{key}-pool-active", pool.get("lifecycle-state"), "ACTIVE")
        if inputs.get("verify_private_workers"):
            nodes = pool.get("nodes") or []
            public_ips = [node["public-ip"] for node in nodes if node.get("public-ip")]
            run.check(f"{key}-worker-private-addresses", "The managed workers have private IPv4 addresses only.",
                      f"Observed {len(nodes)} worker(s) and public IPs {public_ips}.",
                      bool(nodes) and all(node.get("private-ip") for node in nodes) and not public_ips)
        node_config = pool.get("node-config-details") or {}
        if "workers" in groups:
            run.check(f"{key}-worker-nsg", f"The node pool uses {groups['workers']}.",
                      json.dumps(node_config.get("nsg-ids")), groups["workers"] in (node_config.get("nsg-ids") or []))
        if "pods" in subnets and "pods" in groups:
            pod_config = node_config.get("node-pool-pod-network-option-details") or {}
            run.compare(f"{key}-pod-subnets", pod_config.get("pod-subnet-ids"), [subnets["pods"]])
            run.check(f"{key}-pod-nsg", f"The pod network uses {groups['pods']}.",
                      json.dumps(pod_config.get("pod-nsg-ids")), groups["pods"] in (pod_config.get("pod-nsg-ids") or []))
    run.check("managed-node-pools", "At least one managed node pool is deployed.", str(sorted(pools)), bool(pools))
    for name in case.get("addons", []):
        addon = run.resource(f"addon-{name}", "ce", "cluster", "get-addon", "--cluster-id", cluster_id,
                             "--addon-name", name)
        run.compare(f"{name}-state", addon.get("lifecycle-state"), "ACTIVE")
    if run.args.case == "private-operator-services" or inputs.get("verify_private_vm"):
        instance = (outputs.get("operator") or {}).get("id")
        if instance:
            vnics = run.resource("operator-vnics", "compute", "instance", "list-vnics", "--instance-id",
                                 require_id(instance, "instance"), "--all")
            run.check("private-operator-vnics", "The operator has a private VNIC in its expected subnet and no public IP.",
                      json.dumps([{key: vnic.get(key) for key in ("private-ip", "public-ip", "subnet-id")} for vnic in vnics]),
                      bool(vnics) and all(not vnic.get("public-ip") for vnic in vnics)
                      and any(vnic.get("subnet-id") == subnets.get("operator") for vnic in vnics))
        else:
            run.check("private-operator-vnics", "The case deploys a private operator.", "No operator ID was exported.", False)
    if run.args.case == "native-existing-vcn":
        check_existing(run, inputs, outputs, cluster)
    check_runtime_policy(run, outputs)
    return cluster


def check_existing(run, inputs, outputs, cluster):
    subnets = role_ids(inputs.get("existing_subnet_ids", {}), "subnet")
    groups = role_ids(inputs.get("reused_nsg_ids", {}), "networksecuritygroup")
    expected_vcn = require_id(inputs.get("existing_vcn_id"), "vcn")
    if not subnets or not groups:
        raise Blocked("Supply existing_subnet_ids and at least one reused_nsg_ids entry for the mixed NSG case.")
    run.compare("existing-vcn", outputs["vcn_id"], expected_vcn)
    run.compare("existing-subnet-ids", outputs["subnet_ids"], subnets)
    for role, group in groups.items():
        run.compare(f"{role}-reused-nsg-id", outputs["nsg_ids"].get(role), group)
    created_roles = set(outputs["nsg_ids"]) - set(groups)
    run.check("new-role-nsgs", "At least one other role uses a newly allocated NSG.",
              f"Role NSG IDs omitted from the reuse map {sorted(created_roles)}.",
              bool(created_roles) and all(outputs["nsg_ids"][role] not in groups.values() for role in created_roles))
    expected_compartment = require_id(inputs.get("network_compartment_id"), "compartment")
    observed = baseline_snapshot(run, expected_vcn, subnets, groups)
    vcn = run.resource("existing-network-compartment", "network", "vcn", "get", "--vcn-id", expected_vcn)
    run.compare("network-compartment", vcn.get("compartment-id"), expected_compartment)
    run.check("separate-compartments", "The cluster and VCN have different compartment OCIDs.",
              f"Cluster {cluster.get('compartment-id')}. Network {vcn.get('compartment-id')}.",
              cluster.get("compartment-id") != vcn.get("compartment-id"))
    save_json(run.directory / "post-apply-network.json", observed)
    if run.args.baseline:
        baseline = json.loads(run.args.baseline.read_text(encoding="utf-8"))
        same = observed == baseline
        run.check("existing-network-baseline", "Pre-apply and post-apply resource IDs and rules match.",
                  "The normalized snapshots match." if same else "The normalized snapshots differ.",
                  same, evidence=["post-apply-network.json"])
    else:
        run.check("existing-network-baseline", "Supply the pre-apply network snapshot.",
                  "The runner saved the post-apply snapshot.", False, status="BLOCKED",
                  evidence=["post-apply-network.json"])

def check_runtime_policy(run, outputs):
    runtime_policy = (outputs.get("iam") or {}).get("runtime_policy")
    if runtime_policy:
        policy = run.resource("runtime-policy", "iam", "policy", "get", "--policy-id",
                              require_id(runtime_policy, "policy"))
        expected_statements = sorted(outputs.get("required_iam_statements") or [])
        run.compare("managed-runtime-policy", sorted(policy.get("statements") or []), expected_statements)


def kubernetes_checks(run, case, cluster, server_args=(), kubeconfig=None):
    config = kubeconfig or run.args.kubeconfig
    if not config:
        return False
    command = ["kubectl", "--kubeconfig", str(config), *server_args, "--request-timeout=12s"]
    if not server_args:
        current = run.command("kube-context-server", command + [
            "config", "view", "--minify", "-o", "jsonpath={.clusters[0].cluster.server}",
        ], mode="text")
        endpoints = cluster.get("endpoints") or {}
        verified_endpoint = {"public-api-allowlist": "public-endpoint", "native-dual-stack": "private-endpoint"}.get(run.args.case)
        addresses = [endpoints.get(verified_endpoint)] if verified_endpoint else endpoints.values()
        if current.strip().rstrip("/").removeprefix("https://") not in {
            value.rstrip("/").removeprefix("https://") for value in addresses if isinstance(value, str)
        }:
            raise Blocked(f"The kubeconfig's active server must match the cluster's {verified_endpoint or 'endpoint'}.")
    data = run.command("kubectl-nodes", command + ["get", "nodes", "-o", "json"])
    observed_nodes = []
    has_ready_node = False
    for node in sorted(data["items"], key=lambda item: item["metadata"]["name"]):
        status = node.get("status") or {}
        ready = next((condition.get("status") for condition in status.get("conditions", [])
                      if condition.get("type") == "Ready"), None)
        has_ready_node |= ready == "True"
        readiness = {"True": "Ready", "False": "NotReady"}.get(ready, "Unknown")
        private_ips = ", ".join(address["address"] for address in status.get("addresses", [])
                                if address.get("type") == "InternalIP") or "unreported"
        version = (status.get("nodeInfo") or {}).get("kubeletVersion") or "unreported"
        observed_nodes.append(f"{node['metadata']['name']} {readiness}. Internal IP {private_ips}. Kubelet {version}.")
    run.check("ready-nodes", "An authenticated API request succeeds and at least one worker is Ready.",
              "\n".join(observed_nodes) or "Kubernetes returned no nodes.", has_ready_node)
    if "KubernetesMetricsServer" in case.get("addons", []):
        result = run.command("kubectl-top", command + ["top", "nodes"], mode="text")
        run.check("metrics-api", "The Metrics API returns node metrics.", result[:1000], len(result.splitlines()) > 1)
    return True


def manual_checks(run, case, inputs, cluster_id):
    path = run.args.evidence
    bundle = json.loads(path.read_text(encoding="utf-8")) if path else {}
    if bundle and (bundle.get("case") != run.args.case or bundle.get("cluster_id") != cluster_id
                   or bundle.get("region") != run.args.region):
        raise Blocked("The evidence manifest must match the case, OCI region and deployed cluster ID.")
    necessary = dict(case["manual"])
    if not inputs.get("verify_cloud_init"):
        necessary.pop("worker-cloud-init", None)
    if run.args.case == "native-existing-vcn":
        necessary.setdefault("mixed-nsg-ownership", "Show that any omitted role NSGs were created by the deployment and the supplied role NSG was reused.")
    entries = bundle.get("checks", {})
    for key, description in necessary.items():
        item = entries.get(key)
        if not item:
            run.check(key, description, "Waiting for operator evidence.", False, status="BLOCKED", evidence=[])
            continue
        status = item.get("status", "BLOCKED")
        observed = str(item.get("observed", "")).strip()
        if status not in {"PASS", "FAIL", "BLOCKED"} or not observed:
            raise Blocked(f"Evidence check {key} requires a status and observation.")
        attached, images = copy_exhibits(run, path.parent, key, item)
        if status == "PASS" and not attached:
            status = "BLOCKED"
            observed += " Attach a CLI transcript or Console screenshot to support this result."
        run.check(key, description, observed, status == "PASS", status=status, screenshots=images, evidence=attached)
    by_id = {check["id"]: check for check in run.record["checks"]}
    for key, item in entries.items():
        if key in necessary:
            continue
        if key not in by_id:
            raise Blocked(f"The evidence manifest references an unknown check {key!r}.")
        attached, images = copy_exhibits(run, path.parent, key, item)
        by_id[key]["screenshots"].extend(images)
        by_id[key]["evidence"].extend(attached)


def copy_exhibits(run, source_dir, key, item):
    evidence, pictures = [], []
    for position, entry in enumerate(item.get("files", []), 1):
        source = (source_dir / entry).resolve()
        if not source.is_file() or source.suffix.lower() not in {".txt", ".json", ".log"}:
            raise Blocked(f"Missing or unsupported CLI evidence for {key}: {entry}")
        target = f"manual-{key}-{position}{source.suffix.lower()}"
        shutil.copyfile(source, run.directory / target)
        evidence.append(target)
    for position, screenshot in enumerate(item.get("screenshots", []), 1):
        source = (source_dir / screenshot["file"]).resolve()
        if not source.is_file() or source.suffix.lower() not in {".png", ".jpg", ".jpeg"}:
            raise Blocked(f"Missing or unsupported screenshot for {key}: {source}")
        target = f"console-{key}-{position}{source.suffix.lower()}"
        shutil.copyfile(source, run.directory / target)
        evidence.append(target)
        pictures.append({"file": target, "caption": screenshot["caption"]})
    return evidence, pictures


def options():
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog=f"Run object-storage-state separately with {CASE_CATALOG['object-storage-state']['runner']}.",
    )
    parser.add_argument("--case", choices=[*CASES, "snapshot-existing"], required=True)
    parser.add_argument("--region", required=True)
    parser.add_argument("--stack")
    parser.add_argument("--project", type=Path, default=HERE.parent.parent / "oci-modules")
    parser.add_argument("--inputs", type=Path)
    parser.add_argument("--deployment-input", type=Path,
                        help="Archive and embed the exact YAML or JSON used by Pulumi")
    parser.add_argument("--outputs", type=Path, help="Previously saved output from pulumi stack output oke --json")
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--kubeconfig", type=Path)
    parser.add_argument("--profile")
    parser.add_argument("--bastion-id")
    parser.add_argument("--output-dir", type=Path, default=HERE / "runs")
    parser.add_argument("--lock", type=Path, default=Path.home() / ".cache" / "oke-eval" / "eval.lock")
    parser.add_argument("--wait-lock", action="store_true")
    args = parser.parse_args()
    if args.case != "snapshot-existing" and not args.stack:
        parser.error("--stack is required for an eval")
    if args.case == "snapshot-existing" and not args.inputs:
        parser.error("--inputs is required for a baseline snapshot")
    if args.case == "public-api-allowlist" and args.bastion_id:
        parser.error("the public API case requires a direct public kubeconfig from an approved client")
    return args


def main():
    args = options()
    case = CASES.get(args.case)
    try:
        with one_run(args.lock, args.wait_lock):
            args.output_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            directory = Path(tempfile.mkdtemp(prefix=f"{now():%Y%m%dT%H%M%SZ}-{args.case}-", dir=args.output_dir))
            run = Run(args, directory, case["description"] if case else "Capture pre-deployment network evidence.")
            try:
                if args.deployment_input:
                    suffix = args.deployment_input.suffix.lower()
                    if suffix not in {".yaml", ".yml", ".json"}:
                        raise Blocked("The deployment input must be YAML or JSON.")
                    contents = args.deployment_input.read_bytes()
                    contents.decode("utf-8")
                    evidence_name = f"deployment-input{suffix}"
                    (directory / evidence_name).write_bytes(contents)
                    run.record["deployment_input"] = {"filename": evidence_name, "sha256": sha256(contents).hexdigest()}
                inputs = json.loads(args.inputs.read_text()) if args.inputs else {}
                if case is None:
                    snapshot = baseline_snapshot(run, require_id(inputs.get("existing_vcn_id"), "vcn"),
                                                 role_ids(inputs["existing_subnet_ids"], "subnet"),
                                                 role_ids(inputs.get("reused_nsg_ids", {}), "networksecuritygroup"))
                    save_json(directory / "baseline.json", snapshot)
                    run.check("baseline", "Capture existing network inventory and rules.",
                              "Saved the pre-deployment network snapshot.", True, evidence=["baseline.json"])
                else:
                    outputs = (json.loads(args.outputs.read_text()) if args.outputs else run.command(
                        "pulumi-outputs", ["pulumi", "stack", "output", "oke", "--json", "--stack", args.stack],
                        cwd=args.project,
                    ))
                    cluster = live_checks(run, case, inputs, outputs)
                    try:
                        if args.bastion_id:
                            require_id(args.bastion_id, "bastion")
                            with api_tunnel(run, cluster) as (server_args, kubeconfig):
                                kubernetes_checks(run, case, cluster, server_args, kubeconfig)
                        elif not kubernetes_checks(run, case, cluster):
                            raise Blocked("Supply --kubeconfig from a reachable probe or --bastion-id for the private IPv4 endpoint.")
                    except (Blocked, BastionError) as error:
                        run.check("kubernetes-probe", "Verify the API and managed nodes from the selected source.",
                                  str(error), False, status="BLOCKED")
                    manual_checks(run, case, inputs, outputs["cluster_id"])
            except (Blocked, KeyError, ValueError, OSError, TypeError, KeyboardInterrupt) as error:
                run.check("evaluation-incomplete", "Collect all required evidence.",
                          str(error) or type(error).__name__, False, status="BLOCKED", evidence=[])
            status = run.finish()
            print(f"{status}  {directory / 'evidence.docx'}")
            return {"PASS": 0, "FAIL": 1, "BLOCKED": 2}[status]
    except Blocked as error:
        print(f"BLOCKED  {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    def interrupted(_signum, _frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, interrupted)
    sys.exit(main())
