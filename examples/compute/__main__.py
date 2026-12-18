import pulumi

from oci_modules import load_config
from oci_modules.compute import VmGroup
from oci_modules.network import Vcn


stack = pulumi.Config()
inputs = load_config(stack.get("inputFile") or "single-private-vm.yaml")
compartment = stack.get("compartmentId")
protect = stack.get_bool("protectResources", default=True)
if inputs.vcn is None:
    subnet_refs = {"existing": stack.require("subnetId")}
else:
    network = Vcn("network", inputs.vcn, compartment_id=compartment, protect=protect)
    subnet_refs = network.subnets
    pulumi.export("vcn_id", network.vcn_id)
    pulumi.export("subnet_ids", {key: subnet.id for key, subnet in network.subnets.items()})

compute = VmGroup(
    "compute", inputs.vms,
    subnet_refs=subnet_refs,
    compartment_id=compartment,
    ssh_public_keys=[stack.require("sshPublicKey")],
    protect=protect,
)
pulumi.export("instances", compute.instances)
