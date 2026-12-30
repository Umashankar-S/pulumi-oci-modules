import pulumi

from oci_modules import ExistingOkeNetwork, Oke, Vcn, VmGroup, load_config, load_oke_config, load_postgres_config
from oci_modules.postgres import deploy_postgres


stack = pulumi.Config()
vcn_config = load_config(stack.get("networkInputFile") or "network.yaml").vcn
vm_definitions = load_config(stack.get("computeInputFile") or "compute.yaml").vms
cluster = load_oke_config(stack.get("okeInputFile") or "flannel.yaml")
database_config = load_postgres_config(stack.get("postgresInputFile") or "postgres.yaml")
if vcn_config is None:
    raise ValueError("The Network input file must define vcn.")
if not vm_definitions:
    raise ValueError("The Compute input file must define vms.")
if database_config.vcn is not None or not database_config.postgres.subnet_key:
    raise ValueError("The PostgreSQL input must select a shared subnet with postgres.subnet_key and omit vcn.")

compartment = stack.require("compartmentId")
protect = stack.get_bool("protectResources", default=True)
ssh_key = stack.require("sshPublicKey")
postgres_password = stack.require_secret("postgresAdminPassword")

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
postgres = deploy_postgres(
    "postgres", database_config, network=network, compartment_id=compartment,
    admin_password=postgres_password, protect=protect,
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
pulumi.export("postgres", postgres.outputs)
