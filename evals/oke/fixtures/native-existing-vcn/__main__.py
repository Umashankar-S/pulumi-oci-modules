"""Build the disposable VCN and API NSG before the OKE deployment."""

from pathlib import Path
import sys

import pulumi
from pulumi_oci import core

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "oci-modules"))

from oci_modules import Vcn, load_oke_config
from oci_modules.nsg import NetworkSecurityGroups
from oci_modules.oke_network import managed_vcn_config, oke_nsgs


config = load_oke_config(Path(__file__).with_name("fixture.yaml"))
compartment = config.network_compartment_id
vcn_config = managed_vcn_config(config, compartment)
network = Vcn("native-existing-eval", vcn_config, compartment_id=compartment, protect=False)

# The imported API NSG must already allow the subnet peers before the worker
# and pod NSGs exist. Use their dedicated subnet CIDRs for those rules.
osn = [
    service for service in core.get_services().services
    if service.name.startswith("All ") and service.name.endswith(" Services In Oracle Services Network")
]
if len(osn) != 1:
    raise ValueError("Expected a single regional All Services OSN label")
api_group = oke_nsgs(config, osn[0].cidr_block)["api"]
for rule in api_group.rules.values():
    if rule.peer_type == "NETWORK_SECURITY_GROUP":
        rule.peer = vcn_config.subnets[rule.peer].cidr
        rule.peer_type = "CIDR_BLOCK"
groups = NetworkSecurityGroups(
    "native-existing-eval", {"api": api_group},
    vcn_id=network.vcn_id, compartment_id=compartment,
)

pulumi.export("api_nsg_id", groups.ids["api"])
pulumi.export("vcn_id", network.vcn_id)
pulumi.export("subnet_ids", {key: subnet.id for key, subnet in network.subnets.items()})
