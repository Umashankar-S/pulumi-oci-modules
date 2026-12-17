"""Deploy independent public egress addresses with private SSH access through BA1."""

from pathlib import Path
import sys

import pulumi

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "oci-modules"))
from oci_modules import Vcn, VmGroup, load_config
from oci_modules.nsg import NetworkSecurityGroups, NsgConfig, NsgRule


config = pulumi.Config()
network_config = load_config(Path(__file__).with_name("clients.yaml"))
compartment = config.require("compartmentId")
network = Vcn("public-api-clients", network_config.vcn, compartment_id=compartment, protect=False)
groups = NetworkSecurityGroups(
    "public-api-clients",
    {"clients": NsgConfig(rules={
        "ssh-from-ba1": NsgRule(direction="INGRESS", protocol="6",
                               peer=config.get("sshSourceCidr") or "10.25.0.242/32",
                               destination_ports={"min": 22, "max": 22}),
        "kubernetes-api": NsgRule(direction="EGRESS", protocol="6", peer="0.0.0.0/0",
                                 destination_ports={"min": 6443, "max": 6443}),
    })},
    vcn_id=network.vcn_id,
    compartment_id=compartment,
)
clients = VmGroup(
    "api-client", network_config.vms, compartment_id=compartment, subnet_refs=network.subnets,
    nsg_refs={role: [groups.ids["clients"]] for role in network_config.vms},
    ssh_public_keys=[config.require("sshPublicKey")], protect=False,
)
pulumi.export("clients", {role: replicas["1"] for role, replicas in clients.instances.items()})
pulumi.export("vcn_id", network.vcn_id)
pulumi.export("route_table_id", network.route_tables["subnets"]["clients"])
pulumi.export("internet_gateway_id", network.gateways["internet"])
pulumi.export("nsg_id", groups.ids["clients"])
