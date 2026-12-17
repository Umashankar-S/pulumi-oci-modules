import pulumi

from oci_modules import load_config
from oci_modules.compute import VmGroup


stack = pulumi.Config()
inputs = load_config(stack.get("inputFile") or "single-private-vm.yaml")
compute = VmGroup(
    "compute", inputs.vms,
    subnet_refs={"existing": stack.require("subnetId")},
    compartment_id=stack.get("compartmentId"),
    ssh_public_keys=[stack.require("sshPublicKey")],
    protect=stack.get_bool("protectResources", default=True),
)
pulumi.export("instances", compute.instances)
