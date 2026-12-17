"""
OKE module

Creates an OKE (Kubernetes) cluster with exactly one node pool. Parameterized
so callers control shape/size/node count without touching this file.
"""

from dataclasses import dataclass
from typing import Optional

import pulumi
import pulumi_oci as oci


@dataclass
class OkeArgs:
    compartment_id: pulumi.Input[str]
    vcn_id: pulumi.Input[str]
    subnet_id: pulumi.Input[str]
    availability_domain: pulumi.Input[str]
    ssh_public_key: pulumi.Input[str]
    cluster_type: str = "BASIC_CLUSTER"
    kubernetes_version: Optional[str] = None  # None => auto-pick latest supported
    node_pool_size: int = 2
    node_shape: str = "VM.Standard.E4.Flex"
    node_ocpus: float = 2
    node_memory_in_gbs: float = 16
    node_boot_volume_gbs: int = 50


class Oke(pulumi.ComponentResource):
    """An OKE cluster with a single node pool."""

    def __init__(self, name: str, args: OkeArgs, opts: Optional[pulumi.ResourceOptions] = None):
        super().__init__("oci-infra:containerengine:Oke", name, {}, opts)
        child_opts = pulumi.ResourceOptions(parent=self)

        kubernetes_version = args.kubernetes_version
        if kubernetes_version is None:
            cluster_options = oci.containerengine.get_cluster_option(cluster_option_id="all")
            kubernetes_version = cluster_options.kubernetes_versions[-1]

        self.cluster = oci.containerengine.Cluster(
            f"{name}-cluster",
            compartment_id=args.compartment_id,
            name=f"{name}-cluster",
            kubernetes_version=kubernetes_version,
            vcn_id=args.vcn_id,
            endpoint_config=oci.containerengine.ClusterEndpointConfigArgs(
                subnet_id=args.subnet_id,
                is_public_ip_enabled=True,
            ),
            options=oci.containerengine.ClusterOptionsArgs(
                service_lb_subnet_ids=[args.subnet_id],
            ),
            type=args.cluster_type,
            opts=child_opts,
        )

        # Node image recommended by OKE for the chosen node shape / version.
        # Inspect node_pool_options.sources yourself if you need something
        # specific (GPU shape, ARM, a pinned Oracle Linux release, etc.).
        node_pool_options = oci.containerengine.get_node_pool_option(
            compartment_id=args.compartment_id,
            node_pool_option_id="all",
        )
        node_image_id = node_pool_options.sources[0].image_id

        self.node_pool = oci.containerengine.NodePool(
            f"{name}-node-pool",
            cluster_id=self.cluster.id,
            compartment_id=args.compartment_id,
            name=f"{name}-node-pool",
            kubernetes_version=kubernetes_version,
            node_shape=args.node_shape,
            node_shape_config=oci.containerengine.NodePoolNodeShapeConfigArgs(
                ocpus=args.node_ocpus,
                memory_in_gbs=args.node_memory_in_gbs,
            ),
            node_source_details=oci.containerengine.NodePoolNodeSourceDetailsArgs(
                source_type="IMAGE",
                image_id=node_image_id,
                boot_volume_size_in_gbs=args.node_boot_volume_gbs,
            ),
            node_config_details=oci.containerengine.NodePoolNodeConfigDetailsArgs(
                size=args.node_pool_size,
                placement_configs=[
                    oci.containerengine.NodePoolNodeConfigDetailsPlacementConfigArgs(
                        availability_domain=args.availability_domain,
                        subnet_id=args.subnet_id,
                    )
                ],
            ),
            ssh_public_key=args.ssh_public_key,
            opts=child_opts,
        )

        self.cluster_id = self.cluster.id
        self.kubernetes_version = kubernetes_version

        self.register_outputs({
            "cluster_id": self.cluster.id,
            "node_pool_id": self.node_pool.id,
            "kubernetes_version": kubernetes_version,
        })
