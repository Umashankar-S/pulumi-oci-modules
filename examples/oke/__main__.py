import pulumi

from oci_modules import Oke, load_oke_config


stack = pulumi.Config()
inputs = load_oke_config(stack.get("okeInputFile") or "flannel.yaml")
keys = stack.get_object("sshPublicKeys")
if keys is None:
    keys = []
if not isinstance(keys, list) or any(not isinstance(key, str) for key in keys):
    raise ValueError("sshPublicKeys must be a list of public key strings")

oke = Oke(
    "oke", inputs, compartment_id=stack.get("compartmentId"),
    ssh_public_keys=keys,
    protect=stack.get_bool("protectResources", default=True),
)

pulumi.export("oke", {
    "cluster_id": oke.cluster_id,
    "endpoints": oke.endpoints,
    "kubernetes_version": oke.kubernetes_version,
    "node_pool_ids": oke.node_pool_ids,
    "vcn_id": oke.vcn_id,
    "subnet_ids": oke.subnet_ids,
    "nsg_ids": oke.nsg_ids,
    "operator": oke.operator,
    "addon_ids": oke.addon_ids,
    "iam": oke.iam,
    "required_iam_statements": oke.iam_statements,
})
