"""Exercise the runner without OCI credentials or resources."""

import argparse
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

from PIL import Image

from bastion import BastionError, api_tunnel
from run_eval import (
    Blocked, CASE_CATALOG, CASES, Run, clean, dual_stack_addressing, live_checks, manual_checks, one_run, save_json,
)

CLUSTER = "ocid1.cluster.oc1.iad.cluster"
VCN = "ocid1.vcn.oc1.iad.network"
REGION = "us-ashburn-1"
NETWORK_COMPARTMENT = "ocid1.compartment.oc1..network"


class RunnerTests(unittest.TestCase):
    def test_object_storage_case_requires_a_nonempty_checkpoint(self):
        case_id = "object-storage-state"
        fixture = Path(__file__).parent / CASE_CATALOG[case_id]["runner"]
        verify = runpy.run_path(str(fixture))["verify_deployment"]
        stack_name = verify.__globals__["STACK"]
        with TemporaryDirectory() as folder:
            directory = Path(folder)
            args = argparse.Namespace(case=case_id, stack=stack_name, region=REGION,
                                      bucket="test-bucket", bucket_region=REGION)
            save_json(directory / "stack.json", {"oke": {"cluster_id": CLUSTER, "node_pool_ids": {"system": "pool"}}})
            cluster = {"lifecycle-state": "ACTIVE", "kubernetes-version": "v1.36.1",
                       "endpoint-config": {"is-public-ip-enabled": False}}
            pool = {"lifecycle-state": "ACTIVE", "cluster-id": CLUSTER}
            for checkpoint_size, verdict in ((5, "PASS"), (0, "FAIL")):
                with self.subTest(checkpoint_size=checkpoint_size):
                    run = Run(args, directory, CASE_CATALOG[case_id]["description"])
                    objects = [{"name": f"prefix/project/{stack_name}.json", "size": checkpoint_size}]
                    read_oci = Mock(side_effect=[(cluster, "cluster.txt"), (pool, "pool.txt"), (objects, "objects.txt")])
                    with patch.dict(verify.__globals__, {"command": Mock(return_value="stack.json"), "read_oci": read_oci}):
                        verify(run, args, ["pulumi"], {}, "test-namespace", "prefix/", [])
                    self.assertEqual([check["status"] for check in run.record["checks"]], ["PASS", verdict])

    def test_lock_contention(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "global.lock"
            with one_run(path):
                with self.assertRaises(Blocked), one_run(path):
                    pass
            with one_run(path):
                pass

    def test_redacts_bootstrap_payloads(self):
        result = clean({"data": [{"node-metadata": {"user_data": "secret"}, "id": "visible"}]})
        self.assertEqual(result["data"], [{"node-metadata": "[redacted]", "id": "visible"}])

    def test_dual_stack_checks_fall_back_to_the_raw_cluster_api(self):
        with TemporaryDirectory() as folder:
            args = argparse.Namespace(case="native-dual-stack", stack="offline-fixture", region=REGION)
            run = Run(args, Path(folder), "Dual-stack cluster addressing")
            raw = {"id": CLUSTER, "options": {"ipFamilies": ["IPv4", "IPv6"]},
                   "endpoints": {"ipv6Endpoint": "[fd00::2]:6443"}}
            with patch.object(run, "resource", return_value=raw) as request:
                self.assertEqual(dual_stack_addressing(run, {"endpoints": {}}, CLUSTER),
                                 (["IPv4", "IPv6"], "[fd00::2]:6443"))
            self.assertEqual(request.call_args.args[-1],
                             f"https://containerengine.{REGION}.oraclecloud.com/20180222/clusters/{CLUSTER}")

    def test_bastion_session_is_deleted_when_activation_fails(self):
        with TemporaryDirectory() as folder:
            args = argparse.Namespace(case="flannel-private-ipv4", stack="offline-fixture", region=REGION,
                                      bastion_id="ocid1.bastion.oc1.iad.fixture")
            run = Run(args, Path(folder), "Synthetic Bastion probe")
            session_id = "ocid1.bastionsession.oc1.iad.fixture"
            with patch.object(run, "command"), patch.object(run, "resource", side_effect=[
                {"id": session_id}, {"lifecycle-state": "FAILED"},
            ]), patch.object(run, "oci") as cleanup:
                with self.assertRaises(BastionError), api_tunnel(run, {"endpoints": {"private-endpoint": "10.50.0.2:6443"}}):
                    self.fail("The tunnel cannot open for a failed session")
            self.assertIn(session_id, cleanup.call_args.args)

    def test_six_cases_collect_oci_results(self):
        with TemporaryDirectory() as folder:
            for case_id, case in CASES.items():
                with self.subTest(case=case_id):
                    args = argparse.Namespace(case=case_id, stack="offline-fixture", region=REGION, baseline=None)
                    run = Run(args, Path(folder), case["description"])
                    roles = case["required_roles"]
                    subnets = {role: f"ocid1.subnet.oc1.iad.{role.replace('_', '-')}" for role in roles}
                    groups = {role: f"ocid1.networksecuritygroup.oc1.iad.{role.replace('_', '-')}" for role in roles}
                    public = case.get("public_api", False)
                    dual = case_id == "native-dual-stack"
                    outputs = {"cluster_id": CLUSTER, "vcn_id": VCN, "subnet_ids": subnets, "nsg_ids": groups,
                               "node_pool_ids": {"system": "ocid1.nodepool.oc1.iad.system"},
                               "operator": {"id": "ocid1.instance.oc1.iad.operator"}}
                    cluster = {"id": CLUSTER, "vcn-id": VCN, "lifecycle-state": "ACTIVE",
                               "type": case.get("tier"), "compartment-id": "ocid1.compartment.oc1..cluster",
                               "endpoints": {"ipv6endpoint": "[fd00::2]:6443"},
                               "cluster-pod-network-options": [{"cni-type": case.get("cni")}],
                               "options": {"ip-families": case.get("families")},
                               "endpoint-config": {"is-public-ip-enabled": public, "subnet-id": subnets["api"],
                                                   "nsg-ids": [groups["api"]]}}
                    expectations = {"api_client_cidrs": ["203.0.113.5/32"], "existing_vcn_id": VCN,
                                    "existing_subnet_ids": subnets, "reused_nsg_ids": {"workers": groups["workers"]},
                                    "network_compartment_id": NETWORK_COMPARTMENT}

                    def response(_label, *command):
                        resource, operation = command[1:3]
                        if resource == "cluster" and operation == "get":
                            return cluster
                        if resource == "subnet":
                            return {"id": command[-1], "vcn-id": VCN, "compartment-id": NETWORK_COMPARTMENT,
                                    "cidr-block": "10.50.0.0/24", "ipv6-cidr-blocks": ["fd00::/64"] if dual else [],
                                    "prohibit-public-ip-on-vnic": not (dual or command[-1].endswith(".public-lb")
                                                                      or public and command[-1].endswith(".api")),
                                    "route-table-id": "route", "security-list-ids": ["security"]}
                        if resource == "node-pool":
                            return {"cluster-id": CLUSTER, "lifecycle-state": "ACTIVE", "node-config-details": {
                                "nsg-ids": [groups["workers"]],
                                "node-pool-pod-network-option-details": {
                                    "pod-subnet-ids": [subnets.get("pods")], "pod-nsg-ids": [groups.get("pods")],
                                }
                            }}
                        if resource == "nsg":
                            if operation == "rules":
                                return [{"id": "rule", "direction": "INGRESS", "protocol": "6",
                                         "source-type": "CIDR_BLOCK", "source": "203.0.113.5/32",
                                         "tcp-options": {"destination-port-range": {"min": 6443, "max": 6443}}}]
                            return {"id": command[-1], "vcn-id": VCN}
                        if resource == "instance":
                            return [{"private-ip": "10.50.3.12", "subnet-id": subnets["operator"]}]
                        if resource in {"route-table", "security-list"}:
                            return {}
                        if resource == "vcn":
                            return {"id": VCN, "compartment-id": NETWORK_COMPARTMENT}
                        if operation == "get-addon":
                            return {"lifecycle-state": "ACTIVE"}
                        raise AssertionError(command)

                    with patch.object(run, "resource", side_effect=response):
                        self.assertEqual(live_checks(run, case, expectations, outputs), cluster)
                    checks = run.record["checks"]
                    self.assertFalse([item["id"] for item in checks if item["status"] == "FAIL"])
                    self.assertIn("managed-node-pools", {item["id"] for item in checks})

    def test_report_embeds_console_and_searchable_cli_evidence(self):
        with TemporaryDirectory() as folder:
            directory = Path(folder)
            args = argparse.Namespace(case="public-api-allowlist", stack="offline-fixture", region=REGION,
                                      evidence=directory / "evidence.json")
            case = CASES[args.case]
            (directory / "probe.txt").write_text("TCP 6443 timed out from the synthetic probe.\n")
            Image.new("RGB", (640, 260), "white").save(directory / "fixture.png")
            save_json(args.evidence, {"case": args.case, "region": REGION, "cluster_id": CLUSTER, "checks": {
                "public-denied-api": {"status": "PASS", "observed": "Synthetic private probe fixture.",
                                      "files": ["probe.txt"], "screenshots": [
                                          {"file": "fixture.png", "caption": "Synthetic screenshot fixture"},
                                      ]},
            }})
            run = Run(args, directory, case["description"])
            manual_checks(run, case, {}, CLUSTER)
            self.assertEqual(run.finish(), "PASS")
            with ZipFile(directory / "evidence.docx") as word:
                self.assertIn(b"TCP 6443 timed out", word.read("word/document.xml"))
                self.assertTrue(any(name.startswith("word/media/") for name in word.namelist()))


if __name__ == "__main__":
    unittest.main()
