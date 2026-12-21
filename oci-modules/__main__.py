from pathlib import Path

import pulumi

from oci_modules import Oke, Vcn, VmGroup, load_config, load_oke_config, load_postgres_config
from oci_modules.postgres import deploy_postgres


stack = pulumi.Config()
oke_input = stack.get("okeInputFile")
postgres_input = stack.get("postgresInputFile")
base_input = stack.get("inputFile")
default_input = "example.yaml" if Path("example.yaml").is_file() else "example.sample.yaml"
configuration = load_config(base_input or default_input) if base_input or not (oke_input or postgres_input) else None
compartment = stack.get("compartmentId")
protect = stack.get_bool("protectResources", default=True)
keys = stack.get_object("sshPublicKeys")
if keys is None:
    keys = []
if not isinstance(keys, list) or any(not isinstance(key, str) for key in keys):
    raise ValueError("sshPublicKeys must be a list of public key strings")

network = None
if configuration and configuration.vcn is not None:
    network = Vcn("network", configuration.vcn, compartment_id=compartment, protect=protect)
    pulumi.export("vcn_id", network.vcn_id)
    pulumi.export("ipv6_cidrs", network.ipv6_cidrs)
    pulumi.export("subnets", {key: {"id": subnet.id, "cidr": subnet.cidr, "type": subnet.type,
                                   "ipv6_cidrs": subnet.ipv6_cidrs, "vcn_id": subnet.vcn_id}
                              for key, subnet in network.subnets.items()})
    pulumi.export("route_tables", network.route_tables)
    pulumi.export("security_lists", network.security_lists)
    pulumi.export("gateways", network.gateways)
    pulumi.export("drg_attachment_id", network.drg_attachment_id)

if configuration and configuration.vms:
    compute = VmGroup(
        "compute", configuration.vms, subnet_refs=network.subnets if network else None,
        compartment_id=compartment, ssh_public_keys=keys, protect=protect,
    )
    pulumi.export("instances", compute.instances)

if oke_input:
    oke = Oke("oke", load_oke_config(oke_input), compartment_id=compartment, ssh_public_keys=keys, protect=protect)
    pulumi.export("oke", {
        "cluster_id": oke.cluster_id, "endpoints": oke.endpoints, "kubernetes_version": oke.kubernetes_version,
        "node_pool_ids": oke.node_pool_ids, "vcn_id": oke.vcn_id, "subnet_ids": oke.subnet_ids,
        "nsg_ids": oke.nsg_ids, "operator": oke.operator, "addon_ids": oke.addon_ids, "iam": oke.iam,
        "required_iam_statements": oke.iam_statements,
    })

if postgres_input:
    postgres = deploy_postgres(
        "postgres", load_postgres_config(postgres_input),
        admin_password=stack.require_secret("postgresAdminPassword"),
        compartment_id=compartment, subnet_id=stack.get("postgresSubnetId"),
        network=network, protect=protect,
    )
    pulumi.export("postgres", postgres.outputs)
