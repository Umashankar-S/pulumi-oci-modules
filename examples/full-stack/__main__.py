import pulumi

from oci_modules import ExistingOkeNetwork, Oke, Vcn, VmGroup, load_config, load_oke_config


stack = pulumi.Config()
vcn_config = load_config(stack.get("networkInputFile") or "network.yaml").vcn
vm_definitions = load_config(stack.get("computeInputFile") or "compute.yaml").vms
cluster = load_oke_config(stack.get("okeInputFile") or "flannel.yaml")
if vcn_config is None:
    raise ValueError("The Network input file must define vcn.")
if not vm_definitions:
    raise ValueError("The Compute input file must define vms.")

compartment = stack.require("compartmentId")
protect = stack.get_bool("protectResources", default=True)
ssh_key = stack.require("sshPublicKey")

network = Vcn("network", vcn_config, compartment_id=compartment, protect=protect)
compute = VmGroup(
    "compute", vm_definitions, subnet_refs=network.subnets, compartment_id=compartment,
    ssh_public_keys=[ssh_key], protect=protect,
)
oke = Oke(
    "oke", cluster, compartment_id=compartment, protect=protect,
    existing_network=ExistingOkeNetwork(
        vcn_id=network.vcn_id,
        subnet_ids={key: network.subnets[key].id for key in cluster.subnet_roles},
    ),
)

pulumi.export("vcn_id", network.vcn_id)
pulumi.export("subnet_ids", {key: subnet.id for key, subnet in network.subnets.items()})
pulumi.export("instances", compute.instances)
pulumi.export("oke", {
    "cluster_id": oke.cluster_id,
    "endpoints": oke.endpoints,
    "node_pool_ids": oke.node_pool_ids,
    "nsg_ids": oke.nsg_ids,
})
