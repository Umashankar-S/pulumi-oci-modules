"""
Root Pulumi program for Oracle Cloud Infrastructure (OCI)

Wires together three reusable modules (Pulumi ComponentResources, the
equivalent of Terraform child modules):

  - modules.network.Network  -> VCN + public subnet
  - modules.vm.Vm             -> a Compute VM instance
  - modules.oke.Oke           -> an OKE cluster + one node pool

Object Storage stays inline here since it's a single simple resource; turn it
into its own module the same way if you end up needing more than one bucket.
"""

import pulumi
import pulumi_oci as oci

from modules.network import Network, NetworkArgs
# from modules.vm import Vm, VmArgs
# from modules.oke import Oke, OkeArgs

config = pulumi.Config()

# ---------------------------------------------------------------------------
# Required config
# ---------------------------------------------------------------------------
compartment_id = config.require("compartmentId")
ssh_public_key = config.require("sshPublicKey")

# ---------------------------------------------------------------------------
# Optional config (module defaults are used when these are unset)
# ---------------------------------------------------------------------------
bucket_name = config.get("bucketName") or "pulumi-oci-bucket"
node_pool_size = config.get_int("nodePoolSize")  # None => module default (2)

# ---------------------------------------------------------------------------
# Shared lookups
# ---------------------------------------------------------------------------
ads = oci.identity.get_availability_domains(compartment_id=compartment_id)
availability_domain = ads.availability_domains[0].name

# ---------------------------------------------------------------------------
# 1) Network module
# ---------------------------------------------------------------------------
network = Network(
    "core",
    NetworkArgs(
        compartment_id=compartment_id,
        # vcn_cidr, subnet_cidr, allowed_ssh_cidr all have defaults you can
        # override here, e.g. allowed_ssh_cidr="203.0.113.4/32".
    ),
)

# ---------------------------------------------------------------------------
# 2) VM module
# ---------------------------------------------------------------------------
# vm = Vm(
#     "app-vm",
#     VmArgs(
#         compartment_id=compartment_id,
#         availability_domain=availability_domain,
#         subnet_id=network.subnet_id,
#         ssh_public_key=ssh_public_key,
#         # shape="VM.Standard.E4.Flex", ocpus=1, memory_in_gbs=8 by default
#     ),
# )

# ---------------------------------------------------------------------------
# 3) OKE module (cluster + one node pool)
# ---------------------------------------------------------------------------
# oke_kwargs = dict(
#     compartment_id=compartment_id,
#     vcn_id=network.vcn_id,
#     subnet_id=network.subnet_id,
#     availability_domain=availability_domain,
#     ssh_public_key=ssh_public_key,
# )
# if node_pool_size is not None:
#     oke_kwargs["node_pool_size"] = node_pool_size

# oke = Oke("workloads", OkeArgs(**oke_kwargs))

# ---------------------------------------------------------------------------
# Object Storage bucket (kept inline - see module docstring above)
# ---------------------------------------------------------------------------
namespace = oci.objectstorage.get_namespace(compartment_id=compartment_id).namespace

bucket = oci.objectstorage.Bucket(
    "bucket",
    compartment_id=compartment_id,
    namespace=namespace,
    name=bucket_name,
    access_type="NoPublicAccess",
    storage_tier="Standard",
    versioning="Disabled",
)

# ---------------------------------------------------------------------------
# Stack outputs
# ---------------------------------------------------------------------------
# pulumi.export("vm_public_ip", vm.public_ip)
pulumi.export("bucket_name", bucket.name)
pulumi.export("bucket_namespace", namespace)
# pulumi.export("oke_cluster_id", oke.cluster_id)
# pulumi.export("kubernetes_version", oke.kubernetes_version)
