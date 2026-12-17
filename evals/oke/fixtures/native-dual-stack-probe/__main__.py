"""Provision private probes with different IPv6 access to the API."""

from ipaddress import IPv6Address
from pathlib import Path
import sys

import pulumi
from pulumi_oci import core
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "oci-modules"))
from oci_modules import VmGroup
from oci_modules.config import VmConfig
from oci_modules.nsg import NetworkSecurityGroups, NsgConfig, NsgRule


def attached_vnic(attachments):
    attached = [item.vnic_id for item in attachments if item.state == "ATTACHED"]
    if len(attached) != 1:
        raise ValueError("Expected one attached VNIC on the eval VM")
    return attached[0]


inputs = yaml.safe_load(Path(__file__).with_name("probe.yaml").read_text())
config = pulumi.Config()
compartment = config.require("compartmentId")
vcn = config.require("vcnId")
subnet = config.require("probeSubnetId")
groups = NetworkSecurityGroups(
    "dual-stack-probe",
    {"client": NsgConfig(rules={
        "ssh-from-ba1": NsgRule(
            direction="INGRESS", protocol="6", peer=inputs["ssh_source"], destination_ports={"min": 22, "max": 22},
        ),
        **{
            key: NsgRule(direction="EGRESS", protocol="6", peer=inputs[key],
                         destination_ports={"min": 6443, "max": 6443})
            for key in ("api_ipv4_subnet", "api_ipv6_subnet")
        },
    })},
    vcn_id=vcn,
    compartment_id=compartment,
)
vm = VmGroup(
    "dual-stack-probe",
    {role: VmConfig.model_validate({**inputs["vm"], "subnet_key": "probe"}) for role in ("approved", "denied")},
    compartment_id=compartment, subnet_refs={"probe": subnet},
    nsg_refs={role: [groups.ids["client"]] for role in ("approved", "denied")},
    ssh_public_keys=[config.require("sshPublicKey")], protect=False,
)
probes = {}
for role in ("approved", "denied"):
    instance = vm.instances[role]["1"]
    attachments = core.get_vnic_attachments_output(compartment_id=compartment, instance_id=instance["id"])
    vnic = attachments.vnic_attachments.apply(attached_vnic)
    ip = core.Ipv6(f"{role}-ipv6", vnic_id=vnic, ip_address=inputs[f"{role}_ipv6"])
    probes[role] = {**instance, "ipv6": ip.ip_address.apply(lambda address: str(IPv6Address(address))), "vnic_id": vnic}
pulumi.export("probes", probes)
