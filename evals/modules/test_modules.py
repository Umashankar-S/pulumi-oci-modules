"""Offline coverage for resource wiring and update-sensitive behavior."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import pulumi
from pulumi.runtime import Mocks, set_mocks

from oci_modules import Vcn, VcnConfig, VmConfig, VmGroup, load_config
from oci_modules.image import _ImageSelectionProvider
from oci_modules.network import _subnet_routes


ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "oci-modules" / "example.sample.yaml"
COMPARTMENT = "ocid1.compartment.oc1..example"
EXTERNAL_SUBNET = "ocid1.subnet.oc1.iad.example"
EXISTING_DRG = "ocid1.drg.oc1.iad.example"


class OciMocks(Mocks):
    def __init__(self):
        self.resources = {}

    def new_resource(self, args):
        fields = dict(args.inputs)
        self.resources[args.name, args.typ] = fields
        if args.typ == "oci:Core/instance:Instance":
            fields["privateIp"] = "10.50.1.10"
            if fields["createVnicDetails"]["assignPublicIp"] == "true":
                fields["publicIp"] = "203.0.113.10"
        return f"{args.name}-id", fields

    def call(self, args):
        if args.token == "oci:Core/getServices:getServices":
            return {"services": [{"id": "service-id", "name": "All IAD Services In Oracle Services Network",
                                  "cidrBlock": "all-iad-services-in-oracle-services-network"}]}
        if args.token == "oci:Core/getImages:getImages":
            return {"images": [{"id": "custom-image", "compartmentId": COMPARTMENT}, {"id": "platform-image"}]}
        if args.token == "oci:Core/getShapes:getShapes":
            return {"shapes": [{"name": args.args["shape"], "isFlexible": True,
                                "ocpuOptions": [{"min": 1, "max": 32}],
                                "memoryOptions": [{"minInGbs": 1, "maxInGbs": 512}]}]}
        if args.token == "oci:Identity/getAvailabilityDomains:getAvailabilityDomains":
            return {"availabilityDomains": [{"name": "AD-2"}, {"name": "AD-1"}]}
        if args.token == "oci:Core/getSubnet:getSubnet":
            return {"availabilityDomain": "AD-2", "prohibitPublicIpOnVnic": True}
        raise AssertionError(f"Unexpected provider call {args.token}")


MOCKS = OciMocks()
set_mocks(MOCKS)


class ModuleTests(unittest.TestCase):
    @pulumi.runtime.test
    def test_preemptible_vm_example_passes_capacity_and_public_key(self):
        path = ROOT / "examples" / "compute" / "preemptible-vm.yaml"
        config = load_config(path)
        public_key = "ssh-ed25519 test-public-key"
        compute = VmGroup(
            "preemptible-test", config.vms, compartment_id=COMPARTMENT,
            subnet_refs={"existing": EXTERNAL_SUBNET}, ssh_public_keys=[public_key],
        )

        def verify(_):
            vm = MOCKS.resources["preemptible-test-batch-1", "oci:Core/instance:Instance"]
            self.assertEqual(vm["shape"], "VM.Standard.E4.Flex")
            self.assertEqual(vm["metadata"]["ssh_authorized_keys"], public_key)
            self.assertEqual(vm["preemptibleInstanceConfig"], {
                "preemptionAction": {"type": "TERMINATE", "preserveBootVolume": False},
            })

        return pulumi.Output.from_input(compute.instances).apply(verify)

    def test_json_and_yaml_have_the_same_defaults(self):
        config = load_config(EXAMPLE)
        with TemporaryDirectory() as directory:
            path = Path(directory) / "input.json"
            path.write_text(json.dumps(config.model_dump(exclude_unset=True)), encoding="utf-8")
            self.assertEqual(config, load_config(path))
            path.write_text('{"vcn": {}, "vcn": {}}', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "duplicate configuration key"):
                load_config(path)

    def test_gateway_defaults_and_drg_routes(self):
        private = VcnConfig(subnets={"app": {"cidr": "10.50.1.0/24"}}, gateways={"drg": {"mode": "create"}})
        enabled, routes = _subnet_routes(private)
        self.assertEqual(set(enabled), {"nat", "service", "drg"})
        self.assertEqual({rule.target for rule in routes["app"]}, {"nat", "service"})
        public = VcnConfig(subnets={"edge": {"type": "public", "cidr": "10.50.1.0/24"}})
        self.assertEqual(set(_subnet_routes(public)[0]), {"internet"})
        disconnected = VcnConfig(subnets={"app": {"cidr": "10.50.1.0/24"}}, gateways={
            "nat": {"enabled": False}, "service": {"enabled": False},
        })
        self.assertEqual(_subnet_routes(disconnected), ({}, {"app": []}))

    def test_rejects_overlapping_subnets_and_private_internet_route(self):
        with self.assertRaisesRegex(ValueError, r"vcn\.subnets\.other\.cidr: overlaps"):
            _subnet_routes(VcnConfig(subnets={
                "app": {"cidr": "10.50.1.0/24"}, "other": {"cidr": "10.50.1.128/25"},
            }))
        with self.assertRaisesRegex(ValueError, "private subnets cannot route directly"):
            _subnet_routes(VcnConfig(subnets={
                "public": {"cidr": "10.50.1.0/24", "type": "public"},
                "private": {"cidr": "10.50.2.0/24", "route_table_key": "shared"},
            }, route_tables={"shared": {"rules": [{"destination": "0.0.0.0/0", "target": "internet"}]}}))

    def test_image_refresh_retains_existing_image(self):
        provider = _ImageSelectionProvider()
        original = provider.create({"selector": [COMPARTMENT, "Oracle Linux", "8"], "image_id": "image-a"}).outs
        refreshed = provider.check(original, {**original, "image_id": "image-b"}).inputs
        self.assertEqual(refreshed["image_id"], "image-a")
        self.assertFalse(provider.diff("image-a", original, refreshed).changes)
        changed = provider.check(original, {"selector": [COMPARTMENT, "Oracle Linux", "9"], "image_id": "image-b"}).inputs
        self.assertEqual(provider.update("image-a", original, changed).outs["image_id"], "image-b")
        missing = provider.check({}, {"selector": original["selector"], "image_id": None,
                                      "missing_image_error": "no compatible platform image"})
        self.assertEqual(missing.failures[0].reason, "no compatible platform image")

    @pulumi.runtime.test
    def test_mixed_component_wiring_and_external_subnet(self):
        config = load_config(EXAMPLE)
        vcn_config = config.vcn.model_dump()
        vcn_config["subnets"]["app"]["display_name"] = "application-private"
        remote_cidr = "10.25.0.0/25"
        for direction, endpoint_field in [("ingress", "source"), ("egress", "destination")]:
            vcn_config["subnets"]["edge"][f"{direction}_rules"] = [
                {"protocol": "6", endpoint_field: remote_cidr, "destination_ports": {"min": port, "max": port}}
                for port in [22, 443]
            ]
        vcn_config["gateways"]["drg"] = {"mode": "attach", "existing_drg_id": EXISTING_DRG}
        network = Vcn("network-test", VcnConfig.model_validate(vcn_config), compartment_id=COMPARTMENT)
        definitions = {**config.vms, "app": VmConfig(
            subnet_key="app", count=2, block_volumes={"data": {"size_in_gbs": 100}},
        )}
        compute = VmGroup(
            "vm-test", definitions, subnet_refs=network.subnets,
            compartment_id=COMPARTMENT, ssh_public_keys=["ssh-ed25519 example"],
        )
        independent = VmGroup("external-test", {"app": VmConfig(
            subnet_id=EXTERNAL_SUBNET,
            block_volumes={"data": {"size_in_gbs": 50, "attachment_type": "iscsi"}},
        )},
                              compartment_id=COMPARTMENT, ssh_public_keys=["ssh-ed25519 example"])
        downstream = VmGroup("output-test", {"app": VmConfig(subnet_key="upstream")},
                             subnet_refs={"upstream": pulumi.Output.from_input(EXTERNAL_SUBNET)},
                             compartment_id=COMPARTMENT, ssh_public_keys=["ssh-ed25519 example"])
        with self.assertRaisesRegex(ValueError, "selected subnet prohibits public IPs"):
            VmGroup("invalid-test", {"app": VmConfig(subnet_id=EXTERNAL_SUBNET, assign_public_ip=True)},
                    compartment_id=COMPARTMENT, ssh_public_keys=["ssh-ed25519 example"])

        def verify(outputs):
            ids, _, instances, external, from_output, _ = outputs
            self.assertEqual(set(ids), {"internet", "nat", "service", "drg"})
            self.assertEqual(ids["drg"], EXISTING_DRG)
            self.assertEqual(set(instances["app"]), {"1", "2"})
            self.assertIsNone(instances["app"]["1"]["public_ip"])
            self.assertEqual(instances["edge"]["1"]["public_ip"], "203.0.113.10")
            self.assertEqual(external["app"]["1"]["subnet_id"], EXTERNAL_SUBNET)
            self.assertEqual(from_output["app"]["1"]["subnet_id"], EXTERNAL_SUBNET)
            resources = MOCKS.resources
            private = resources["network-test-subnet-app", "oci:Core/subnet:Subnet"]
            self.assertTrue(private["prohibitPublicIpOnVnic"])
            attachment = resources["network-test-drg-attachment", "oci:Core/drgAttachment:DrgAttachment"]
            self.assertEqual(attachment["drgId"], EXISTING_DRG)
            self.assertNotIn(("network-test-drg", "oci:Core/drg:Drg"), resources)
            table = resources["network-test-route-subnet-app", "oci:Core/routeTable:RouteTable"]
            self.assertEqual(table["displayName"], "applicat-rt")
            self.assertEqual({rule["networkEntityId"] for rule in table["routeRules"]}, {ids["nat"], ids["service"]})
            rules = resources["network-test-security-subnet-app", "oci:Core/securityList:SecurityList"]
            self.assertEqual(rules["displayName"], "applicat-sl")
            self.assertEqual(rules["ingressSecurityRules"][0]["source"], "10.50.1.0/24")
            osn = next(rule for rule in rules["egressSecurityRules"] if rule["destinationType"] == "SERVICE_CIDR_BLOCK")
            self.assertEqual(osn["tcpOptions"]["max"], 443)
            for subnet_key, cidr in [("app", "10.50.1.0/24"), ("edge", "10.50.2.0/24")]:
                subnet_rules = resources[f"network-test-security-subnet-{subnet_key}", "oci:Core/securityList:SecurityList"]
                ssh = next(rule for rule in subnet_rules["egressSecurityRules"]
                           if rule["protocol"] == "6" and rule["destination"] == cidr)
                self.assertEqual(ssh["tcpOptions"], {"min": 22, "max": 22})
                self.assertFalse(ssh["stateless"])
            edge_rules = resources["network-test-security-subnet-edge", "oci:Core/securityList:SecurityList"]
            for direction, endpoint_field in [("ingress", "source"), ("egress", "destination")]:
                remote_rules = [rule for rule in edge_rules[f"{direction}SecurityRules"]
                                if rule[endpoint_field] == remote_cidr]
                self.assertCountEqual([rule["tcpOptions"] for rule in remote_rules],
                                      [{"min": 22, "max": 22}, {"min": 443, "max": 443}])
                self.assertTrue(all(rule["protocol"] == "6" and not rule["stateless"] for rule in remote_rules))
            vm = resources["vm-test-app-1", "oci:Core/instance:Instance"]
            self.assertNotIn("preemptibleInstanceConfig", vm)
            self.assertEqual(vm["availabilityDomain"], "AD-1")
            self.assertEqual(vm["sourceDetails"]["sourceId"], "platform-image")
            self.assertEqual(vm["shapeConfig"]["memoryInGbs"], 16)
            self.assertEqual(resources["external-test-app-1", "oci:Core/instance:Instance"]["availabilityDomain"], "AD-2")
            self.assertEqual(resources["output-test-app-1", "oci:Core/instance:Instance"]["availabilityDomain"], "AD-2")
            for replica, instance_outputs in instances["app"].items():
                volume_name = f"vm-test-app-{replica}/data/data"
                volume = resources[volume_name, "oci:Core/volume:Volume"]
                attachment = resources[volume_name, "oci:Core/volumeAttachment:VolumeAttachment"]
                self.assertEqual(volume["sizeInGbs"], "100")
                self.assertEqual(volume["availabilityDomain"], "AD-1")
                self.assertEqual(attachment["attachmentType"], "paravirtualized")
                self.assertEqual(attachment["instanceId"], instance_outputs["id"])
                self.assertEqual(attachment["volumeId"], instance_outputs["block_volumes"]["data"]["id"])
            self.assertNotEqual(instances["app"]["1"]["block_volumes"], instances["app"]["2"]["block_volumes"])
            self.assertNotIn("block_volumes", from_output["app"]["1"])
            self.assertEqual(resources["external-test-app-1/data/data", "oci:Core/volume:Volume"]["availabilityDomain"], "AD-2")
            iscsi = resources["external-test-app-1/data/data", "oci:Core/volumeAttachment:VolumeAttachment"]
            self.assertEqual(iscsi["attachmentType"], "iscsi")

        return pulumi.Output.all(network.gateways, network.subnets["app"].id,
                                 compute.instances, independent.instances, downstream.instances,
                                 network.drg_attachment_id).apply(verify)


if __name__ == "__main__":
    unittest.main()
