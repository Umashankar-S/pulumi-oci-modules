"""Offline OKE configuration and resource graph coverage."""

from base64 import b64decode
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import json
import unittest
from unittest.mock import patch

import pulumi
from pulumi.runtime import set_mocks
from pulumi.runtime.rpc import unwrap_rpc_secret

from oci_modules import ExistingOkeNetwork, Oke, OkeConfig, load_oke_config
from oci_modules.network import _subnet_routes
from oci_modules.nsg import validate_nsg_vcn
from oci_modules.oke_network import managed_vcn_config
from test_modules import COMPARTMENT, MOCKS, ROOT, OciMocks

EXAMPLES = ROOT / "examples" / "oke"
VERSION = "v1.34.10"
NETWORK_COMPARTMENT = "ocid1.compartment.oc1..network"
TENANCY = "ocid1.tenancy.oc1..example"
VCN = "ocid1.vcn.oc1.iad.external"
SUBNETS = {role: f"ocid1.subnet.oc1.iad.{role}" for role in ("api", "workers", "pods")}
WORKER_GROUP = "ocid1.networksecuritygroup.oc1.iad.worker"
WORKER_INSTANCE = "ocid1.instance.oc1.iad.worker"


class OkeMocks(OciMocks):
    def new_resource(self, args):
        name, output = super().new_resource(args)
        if args.typ == "oci:Core/vcn:Vcn" and args.inputs.get("isIpv6enabled"):
            output["ipv6cidrBlocks"] = args.inputs.get("ipv6privateCidrBlocks") or ["2600:abc:de00::/56"]
        if args.typ == "oci:ContainerEngine/cluster:Cluster":
            output["endpoints"] = [{"privateEndpoint": "10.50.0.8:6443", "ipv6endpoint": "[fd00::8]:6443"}]
        return name, output

    def call(self, args):
        token = args.token
        if token == "oci:ContainerEngine/getClusterOption:getClusterOption":
            return {"kubernetesVersions": [VERSION]}
        if token == "oci:ContainerEngine/getNodePoolOption:getNodePoolOption":
            return {"sources": [
                {"imageId": "ocid1.image.oc1.iad.okeimage",
                 "sourceName": "Oracle-Linux-8.10-2026.10.16-0-OKE-1.34.10-2067", "sourceType": "IMAGE"},
                {"imageId": "ocid1.image.oc1.iad.platform", "sourceName": "Oracle-Linux-8.10-2026.10.16-0"},
            ]}
        if token == "oci:ContainerEngine/getAddonOptions:getAddonOptions":
            return {"addonOptions": [{"name": args.args["addonName"], "versions": [
                {"versionNumber": "1.0.0", "status": "ACTIVE", "configurations": []},
            ]}]}
        if token == "oci:Core/getShapes:getShapes":
            catalog = super().call(args)
            catalog["shapes"][0]["maxVnicAttachments"] = 4
            catalog["shapes"][0]["ocpus"] = 1
            catalog["shapes"][0]["memoryOptions"][0]["defaultPerOcpuInGbs"] = 16
            return catalog
        if token == "oci:Core/getVcn:getVcn":
            return {"cidrBlocks": ["10.60.0.0/16"], "compartmentId": NETWORK_COMPARTMENT}
        if token == "oci:Core/getSubnet:getSubnet":
            role = args.args["subnetId"].split(".")[-1]
            if role in SUBNETS:
                cidrs = {"api": "10.60.0.0/24", "workers": "10.60.1.0/24", "pods": "10.60.16.0/20"}
                return {"cidrBlock": cidrs[role], "compartmentId": NETWORK_COMPARTMENT, "vcnId": VCN,
                        "routeTableId": "routing", "securityListIds": ["baseline"], "prohibitPublicIpOnVnic": True}
        if token == "oci:Core/getRouteTables:getRouteTables":
            return {"routeTables": [{"id": "routing", "routeRules": [
                {"destinationType": "SERVICE_CIDR_BLOCK", "destination": "all-iad-services-in-oracle-services-network",
                 "networkEntityId": "ocid1.servicegateway.oc1.iad.osn"},
            ]}]}
        if token == "oci:Core/getSecurityLists:getSecurityLists":
            return {"securityLists": [{"id": "baseline", "ingressSecurityRules": []}]}
        if token == "oci:Core/getNetworkSecurityGroup:getNetworkSecurityGroup":
            nsg_id = args.args["networkSecurityGroupId"]
            return {"vcnId": VCN if nsg_id == WORKER_GROUP else "operator-test-network-vcn-id"}
        return super().call(args)


class OkeConfigTests(unittest.TestCase):
    def test_packaged_acceptance_configs_match_case_definitions(self):
        suite = ROOT / "evals" / "oke"
        cases = json.loads((suite / "cases.json").read_text())
        self.assertEqual(len(cases), 7)
        for case_id, case in cases.items():
            with self.subTest(case=case_id):
                config = load_oke_config(suite / case["deployment_input"])
                if "runner" in case:
                    self.assertTrue((suite / case["runner"]).is_file())
                else:
                    expected = json.loads((suite / case["expected_input"]).read_text())
                    self.assertEqual(config.kubernetes_version, expected["kubernetes_version"])
                    self.assertEqual(config.api.client_cidrs, expected["api_client_cidrs"])
                    self.assertEqual(config.api.public, case["public_api"])
                    self.assertTrue(set(case["required_roles"]) <= config.subnet_roles.keys())
                if config.network.mode == "create":
                    _subnet_routes(managed_vcn_config(config, COMPARTMENT))

    def test_yaml_and_json_load_same_inputs_and_relative_cloud_init(self):
        yaml_file = EXAMPLES / "flannel.yaml"
        spec = load_oke_config(yaml_file)
        self.assertIn("oke_init_script", spec.node_pools["system"].cloud_init)
        self.assertIsNone(spec.node_pools["system"].cloud_init_path)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "cluster.json"
            path.write_text(json.dumps(spec.model_dump(exclude_unset=True)), encoding="utf-8")
            self.assertEqual(spec, load_oke_config(path))
            path.write_text(json.dumps({"kubernetes_version": VERSION, "node_pools": {
                "system": {"cloud_init_path": "missing.sh"},
            }}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "node_pools.system.cloud_init_path"):
                load_oke_config(path)

    def test_rejects_incompatible_ip_families_and_subnet_placement(self):
        with self.assertRaisesRegex(ValueError, "unsupported for FLANNEL_OVERLAY"):
            OkeConfig(kubernetes_version=VERSION, cni="FLANNEL_OVERLAY", ip_families=["IPv4", "IPv6"],
                      node_pools={"system": {}})
        config = load_oke_config(EXAMPLES / "vcn-native-dual-stack.yaml")
        vcn = managed_vcn_config(config, COMPARTMENT)
        self.assertEqual({subnet.type for subnet in vcn.subnets.values()}, {"public"})
        self.assertTrue(all(subnet.ipv6_cidr for subnet in vcn.subnets.values()))
        self.assertEqual([route.target for route in _subnet_routes(vcn)[1]["api"]], ["service"])
        config.network.vcn.subnets["pods"].type = "private"
        with self.assertRaisesRegex(ValueError, "pods requires a public subnet"):
            managed_vcn_config(config, COMPARTMENT)

    def test_rejects_managed_addons_on_basic_and_public_api_without_allowlist(self):
        with self.assertRaisesRegex(ValueError, "require an Enhanced cluster"):
            OkeConfig(kubernetes_version=VERSION, node_pools={"system": {}}, addons={"CertManager": {}})
        with self.assertRaisesRegex(ValueError, "client_cidrs is required"):
            OkeConfig(kubernetes_version=VERSION, node_pools={"system": {}}, api={"public": True})

    def test_self_managed_node_iam_requires_explicit_membership_and_enhanced_cluster(self):
        worker_iam = {"dynamic_group": "OracleIdentityCloudService/umassank-dyn-grp"}
        with self.assertRaisesRegex(ValueError, "requires an Enhanced cluster"):
            OkeConfig(kubernetes_version=VERSION, node_pools={"system": {}},
                      iam={"self_managed_nodes": worker_iam})
        with self.assertRaisesRegex(ValueError, "choose either"):
            OkeConfig(kubernetes_version=VERSION, node_pools={"system": {}}, cluster_type="ENHANCED_CLUSTER",
                      iam={"self_managed_nodes": {**worker_iam, "instance_ids": [WORKER_INSTANCE]}})
        with self.assertRaisesRegex(ValueError, "creating a group requires managed IAM and tenancy_id"):
            OkeConfig(kubernetes_version=VERSION, node_pools={"system": {}}, cluster_type="ENHANCED_CLUSTER",
                      iam={"self_managed_nodes": {"instance_ids": [WORKER_INSTANCE]}})


class OkeResourceTests(unittest.TestCase):
    def setUp(self):
        self.mocks = OkeMocks()
        set_mocks(self.mocks)
        self.addCleanup(set_mocks, MOCKS)

    def test_rejects_group_from_another_vcn(self):
        with self.assertRaisesRegex(ValueError, "belongs to VCN"):
            validate_nsg_vcn(WORKER_GROUP, "ocid1.vcn.oc1.iad.different", "network.nsg_ids.workers", None)

    def test_rejects_compartment_placeholder_before_version_lookup(self):
        config = load_oke_config(EXAMPLES / "flannel.yaml")
        with patch("oci_modules.oke.ce.get_cluster_option") as get_cluster_option:
            with self.assertRaisesRegex(ValueError, "Pulumi stack's compartmentId"):
                Oke("invalid-compartment", config, compartment_id="<your OKE compartment OCID>")
            get_cluster_option.assert_not_called()

    def test_reports_missing_oci_version_catalog(self):
        config = load_oke_config(EXAMPLES / "flannel.yaml")
        with patch("oci_modules.oke.ce.get_cluster_option", return_value=SimpleNamespace(kubernetes_versions=None)):
            with self.assertRaisesRegex(ValueError, "OCI returned no OKE versions"):
                Oke("missing-catalog", config, compartment_id=COMPARTMENT)

    @pulumi.runtime.test
    def test_flannel_example_uses_separate_preemptible_pool(self):
        config = load_oke_config(EXAMPLES / "flannel-preemptible.yaml")
        config.node_pools["batch"].availability_domains = ["AD-1", "AD-2"]
        oke = Oke("preemptible-oke", config, compartment_id=COMPARTMENT)

        def verify(_):
            kind = "oci:ContainerEngine/nodePool:NodePool"
            system = self.mocks.resources["preemptible-oke-pool-system", kind]
            batch = self.mocks.resources["preemptible-oke-pool-batch", kind]
            for placement in system["nodeConfigDetails"]["placementConfigs"]:
                self.assertNotIn("preemptibleNodeConfig", placement)
            placements = batch["nodeConfigDetails"]["placementConfigs"]
            self.assertEqual([placement["availabilityDomain"] for placement in placements], ["AD-1", "AD-2"])
            for placement in placements:
                self.assertEqual(placement["preemptibleNodeConfig"], {
                    "preemptionAction": {"type": "TERMINATE", "isPreserveBootVolume": False},
                })
            self.assertEqual(batch["initialNodeLabels"], [{"key": "capacity", "value": "preemptible"}])

        return pulumi.Output.from_input(oke.node_pool_ids).apply(verify)

    @pulumi.runtime.test
    def test_flannel_uses_private_roles_and_custom_cloud_init(self):
        config = load_oke_config(EXAMPLES / "flannel.yaml")
        oke = Oke("flannel-test", config, compartment_id=COMPARTMENT)

        def verify(_):
            resources = self.mocks.resources
            cluster = resources["flannel-test-cluster", "oci:ContainerEngine/cluster:Cluster"]
            self.assertEqual(cluster["name"], "flannel-dev")
            self.assertFalse(cluster["endpointConfig"]["isPublicIpEnabled"])
            self.assertEqual(cluster["clusterPodNetworkOptions"], [{"cniType": "FLANNEL_OVERLAY"}])
            self.assertEqual(set(oke.nsg_ids), {"api", "workers", "public_lb", "internal_lb"})
            pool = resources["flannel-test-pool-system", "oci:ContainerEngine/nodePool:NodePool"]
            self.assertNotIn("nodePoolPodNetworkOptionDetails", pool["nodeConfigDetails"])
            metadata = unwrap_rpc_secret(pool["nodeMetadata"])
            self.assertIn(b"oke_init_script", b64decode(unwrap_rpc_secret(metadata["user_data"])))
            self.assertEqual(pool["nodeConfigDetails"]["nsgIds"], ["flannel-test-nsg-workers-id"])

        return pulumi.Output.all(oke.id, oke.node_pool_ids).apply(verify)

    @pulumi.runtime.test
    def test_existing_network_with_new_and_reused_nsgs_and_autoscaler(self):
        config = load_oke_config(EXAMPLES / "vcn-native-existing.json")
        config.cluster_compartment_id = COMPARTMENT
        config.network_compartment_id = NETWORK_COMPARTMENT
        config.network.vcn_id = None
        config.network.subnet_ids.clear()
        config.network.nsg_ids["workers"] = WORKER_GROUP
        config.iam.policy_compartment_id = TENANCY
        existing = ExistingOkeNetwork(pulumi.Output.from_input(VCN), SUBNETS)
        oke = Oke("existing-test", config, existing_network=existing)

        def verify(values):
            statements, *_ = values
            resources = self.mocks.resources
            self.assertIsInstance(oke.nsg_ids["api"], pulumi.Output)
            self.assertNotIn(("existing-test-nsg-workers", "oci:Core/networkSecurityGroup:NetworkSecurityGroup"), resources)
            self.assertFalse(any(kind in {"oci:Core/vcn:Vcn", "oci:Core/subnet:Subnet"} for _, kind in resources))
            pool = resources["existing-test-pool-apps", "oci:ContainerEngine/nodePool:NodePool"]
            self.assertEqual(pool["nodeConfigDetails"]["nsgIds"], [WORKER_GROUP])
            self.assertEqual(pool["nodeConfigDetails"]["nodePoolPodNetworkOptionDetails"]["podSubnetIds"], [SUBNETS["pods"]])
            self.assertTrue(any("use private-ips" in line and NETWORK_COMPARTMENT in line for line in statements))
            autoscaler_condition = (
                "all {request.principal.type = 'workload', request.principal.namespace = 'kube-system', "
                "request.principal.service_account = 'cluster-autoscaler', "
                "request.principal.cluster_id = 'existing-test-cluster-id'}"
            )
            common = {"use subnets", "use vnics", "inspect compartments"}
            grants = {
                COMPARTMENT: common | {"manage cluster-node-pools", "manage instance-family"},
                NETWORK_COMPARTMENT: common | {"read virtual-network-family"},
            }
            self.assertEqual({line for line in statements if "request.principal.type = 'workload'" in line}, {
                f"Allow any-user to {grant} in compartment id {compartment} where {autoscaler_condition}"
                for compartment, permissions in grants.items() for grant in permissions
            })
            self.assertFalse(any("{CLUSTER_JOIN}" in line for line in statements))
            autoscaler = resources["existing-test-addon-ClusterAutoscaler", "oci:ContainerEngine/addon:Addon"]
            settings = {item["key"]: item["value"] for item in autoscaler["configurations"]}
            self.assertEqual(settings, {"authType": "workload", "nodes": "1:3:existing-test-pool-apps-id"})

        return pulumi.Output.all(oke.iam_statements, oke.node_pool_ids, oke.addon_ids).apply(verify)

    @pulumi.runtime.test
    def test_reuses_domain_dynamic_group_for_self_managed_node_join(self):
        config = OkeConfig(
            kubernetes_version=VERSION, cni="FLANNEL_OVERLAY", cluster_type="ENHANCED_CLUSTER",
            node_pools={"system": {}}, iam={
                "mode": "managed",
                "self_managed_nodes": {"dynamic_group": "OracleIdentityCloudService/umassank-dyn-grp"},
            },
        )
        oke = Oke("external-join", config, compartment_id=COMPARTMENT)

        def verify(_):
            resources = self.mocks.resources
            self.assertFalse(any(kind == "oci:Identity/dynamicGroup:DynamicGroup" for _, kind in resources))
            policy = resources["external-join-runtime", "oci:Identity/policy:Policy"]
            self.assertEqual(policy["statements"], [
                "Allow dynamic-group 'OracleIdentityCloudService'/'umassank-dyn-grp' "
                f"to {{CLUSTER_JOIN}} in compartment id {COMPARTMENT} "
                "where target.cluster.id = 'external-join-cluster-id'"
            ])

        return pulumi.Output.all(oke.iam, oke.iam_statements).apply(verify)

    @pulumi.runtime.test
    def test_creates_self_managed_node_group_for_explicit_instances(self):
        config = OkeConfig(
            kubernetes_version=VERSION, cni="FLANNEL_OVERLAY", cluster_type="ENHANCED_CLUSTER",
            node_pools={"system": {}}, iam={
                "mode": "managed", "tenancy_id": TENANCY,
                "self_managed_nodes": {"instance_ids": [WORKER_INSTANCE]},
            },
        )
        oke = Oke("create-join", config, compartment_id=COMPARTMENT)

        def verify(values):
            iam, statements = values
            resources = self.mocks.resources
            group = resources["create-join-self-managed-nodes", "oci:Identity/dynamicGroup:DynamicGroup"]
            self.assertEqual(group["compartmentId"], TENANCY)
            self.assertEqual(group["matchingRule"], f"ANY {{instance.id = '{WORKER_INSTANCE}'}}")
            self.assertEqual(statements, [
                f"Allow dynamic-group id {iam['self_managed_worker_dynamic_group']} "
                f"to {{CLUSTER_JOIN}} in compartment id {COMPARTMENT} "
                "where target.cluster.id = 'create-join-cluster-id'"
            ])

        return pulumi.Output.all(oke.iam, oke.iam_statements).apply(verify)

    @pulumi.runtime.test
    def test_dual_stack_uses_public_subnets_without_public_api(self):
        config = load_oke_config(EXAMPLES / "vcn-native-dual-stack.yaml")
        oke = Oke("dual-test", config, compartment_id=COMPARTMENT)

        def verify(values):
            statements, *_ = values
            resources = self.mocks.resources
            api = resources["dual-test-network-subnet-api", "oci:Core/subnet:Subnet"]
            self.assertEqual(api["ipv6cidrBlocks"], ["fd30:0caf:50:1::/64"])
            self.assertFalse(api["prohibitInternetIngress"])
            self.assertNotIn("prohibitPublicIpOnVnic", api)
            cluster = resources["dual-test-cluster", "oci:ContainerEngine/cluster:Cluster"]
            self.assertEqual(cluster["options"]["ipFamilies"], ["IPv4", "IPv6"])
            self.assertFalse(cluster["endpointConfig"]["isPublicIpEnabled"])
            self.assertTrue(any("use ipv6s" in line for line in statements))

        return pulumi.Output.all(oke.iam_statements, oke.subnet_ids, oke.node_pool_ids).apply(verify)

    @pulumi.runtime.test
    def test_public_dual_stack_uses_distinct_oracle_prefixes_and_internet_routes(self):
        config = OkeConfig(kubernetes_version=VERSION, ip_families=["IPv4", "IPv6"], node_pools={"system": {}},
                           api={"public": True, "client_cidrs": ["203.0.113.0/24", "2001:db8::/64"]})
        oke = Oke("public-dual-test", config, compartment_id=COMPARTMENT)

        def verify(_):
            resources = self.mocks.resources
            prefix_lists = [resources[f"public-dual-test-network-subnet-{key}", "oci:Core/subnet:Subnet"]
                            ["ipv6cidrBlocks"] for key in ("api", "workers", "pods")]
            self.assertEqual({cidr for prefixes in prefix_lists for cidr in prefixes}, {
                "2600:abc:de00::/64", "2600:abc:de00:1::/64", "2600:abc:de00:5::/64",
            })
            route = resources["public-dual-test-network-route-subnet-api", "oci:Core/routeTable:RouteTable"]
            self.assertEqual({entry["destination"] for entry in route["routeRules"]}, {"0.0.0.0/0", "::/0"})

        return pulumi.Output.all(oke.cluster_id, oke.subnet_ids).apply(verify)

    @pulumi.runtime.test
    def test_operator_uses_compute_and_its_private_nsg(self):
        config = OkeConfig(kubernetes_version=VERSION, node_pools={"system": {}},
                           operator={"ssh_client_cidrs": ["10.0.0.0/24"], "instance_principal": True},
                           iam={"mode": "managed", "tenancy_id": TENANCY})
        oke = Oke("operator-test", config, compartment_id=COMPARTMENT, ssh_public_keys=["ssh-ed25519 example"])

        def verify(_):
            resources = self.mocks.resources
            instance = resources["operator-test-operator-operator-1", "oci:Core/instance:Instance"]
            self.assertEqual(instance["createVnicDetails"]["nsgIds"], ["operator-test-nsg-operator-id"])
            self.assertEqual(instance["createVnicDetails"]["assignPublicIp"], "false")
            self.assertIn("operator_dynamic_group", oke.iam)

        return pulumi.Output.all(oke.operator, oke.iam).apply(verify)
