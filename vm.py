"""
VM module

Creates a single Compute instance on a given subnet. Parameterized so the
same module can be reused for multiple VMs with different shapes/sizes.
"""

from dataclasses import dataclass
from typing import Dict, Optional, Union

import pulumi
import pulumi_oci as oci


@dataclass
class VmArgs:
    compartment_id: pulumi.Input[str]
    availability_domain: pulumi.Input[str]
    subnet_id: pulumi.Input[str]
    ssh_public_key: pulumi.Input[str]
    shape: str = "VM.Standard.E4.Flex"
    ocpus: float = 1
    memory_in_gbs: float = 8
    operating_system: str = "Oracle Linux"
    operating_system_version: str = "8"
    assign_public_ip: bool = True
    defined_tags: Optional[Dict[str, str]] = None


class Vm(pulumi.ComponentResource):
    """A single Compute VM instance."""

    def __init__(self, name: str, args: Union[VmArgs, oci.core.InstanceArgs], opts: Optional[pulumi.ResourceOptions] = None):
        super().__init__("oci-infra:compute:Vm", name, {}, opts)
        child_opts = pulumi.ResourceOptions(parent=self)

        instance_args = self._instance_args(name, args) if isinstance(args, VmArgs) else args
        self.instance = oci.core.Instance(f"{name}-instance", instance_args, opts=child_opts)

        self.id = self.instance.id
        self.public_ip = self.instance.public_ip
        self.private_ip = self.instance.private_ip

        self.register_outputs({
            "id": self.instance.id,
            "public_ip": self.instance.public_ip,
            "private_ip": self.instance.private_ip,
        })

    @staticmethod
    def _instance_args(name: str, args: VmArgs) -> oci.core.InstanceArgs:
        images = oci.core.get_images(
            compartment_id=args.compartment_id,
            operating_system=args.operating_system,
            operating_system_version=args.operating_system_version,
            shape=args.shape,
            sort_by="TIMECREATED",
            sort_order="DESC",
        )
        image_id = images.images[0].id

        return oci.core.InstanceArgs(
            compartment_id=args.compartment_id,
            availability_domain=args.availability_domain,
            shape=args.shape,
            display_name=f"{name}-instance",
            defined_tags=args.defined_tags,
            shape_config=oci.core.InstanceShapeConfigArgs(
                ocpus=args.ocpus,
                memory_in_gbs=args.memory_in_gbs,
            ),
            source_details=oci.core.InstanceSourceDetailsArgs(
                source_type="image",
                source_id=image_id,
            ),
            create_vnic_details=oci.core.InstanceCreateVnicDetailsArgs(
                subnet_id=args.subnet_id,
                assign_public_ip=args.assign_public_ip,
            ),
            metadata={
                "ssh_authorized_keys": args.ssh_public_key,
            },
        )
