"""OCI Compute instances from named definitions and subnet references."""

from base64 import b64encode
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import pulumi
from pulumi_oci import core, identity
from pydantic import TypeAdapter

from .config import Key, VmConfig
from .image import ImageSelection
from .network import SubnetRef
from .nsg import validate_nsg_vcn


_VM_DEFINITIONS = TypeAdapter(dict[Key, VmConfig])
_DEFAULT_SHAPE = VmConfig.model_fields["shape"].default


@dataclass(frozen=True)
class _Placement:
    availability_domain: str
    shape_config: core.InstanceShapeConfigArgs | None


def _shape_config(config: VmConfig, shape, path: str):
    if not shape.is_flexible:
        if config.ocpus is not None or config.memory_in_gbs is not None:
            raise ValueError(f"{path}.shape: {config.shape} has fixed OCPU and memory sizing")
        return None

    ocpu_limits, memory_limits = shape.ocpu_options, shape.memory_options
    ocpus = config.ocpus if config.ocpus is not None else (1 if config.shape == _DEFAULT_SHAPE else shape.ocpus)
    if config.memory_in_gbs is not None:
        memory = config.memory_in_gbs
    elif config.shape == _DEFAULT_SHAPE:
        memory = 16
    else:
        memory = ocpus * memory_limits[0].default_per_ocpu_in_gbs if memory_limits else shape.memory_in_gbs

    if ocpu_limits and not ocpu_limits[0].min <= ocpus <= ocpu_limits[0].max:
        raise ValueError(f"{path}.ocpus: {ocpus} is outside the limits for {config.shape}")
    if memory_limits:
        limits = memory_limits[0]
        minimum = max(limits.min_in_gbs or 0, ocpus * (limits.min_per_ocpu_in_gbs or 0))
        maximum = min(limits.max_in_gbs or float("inf"), ocpus * (limits.max_per_ocpu_in_gbs or float("inf")))
        if not minimum <= memory <= maximum:
            raise ValueError(f"{path}.memory_in_gbs: {memory} is outside {minimum:g}–{maximum:g} GB for {ocpus:g} OCPUs")
    return core.InstanceShapeConfigArgs(ocpus=ocpus, memory_in_gbs=memory)


class VmGroup(pulumi.ComponentResource):
    def __init__(
        self, name: str, definitions: Mapping[str, VmConfig], *,
        subnet_refs: Mapping[str, SubnetRef | pulumi.Input[str]] | None = None,
        nsg_refs: Mapping[str, Sequence[pulumi.Input[str]]] | None = None,
        compartment_id: str | None = None, ssh_public_keys: Sequence[str] = (),
        protect: bool = True, opts: pulumi.ResourceOptions | None = None,
    ):
        definitions = _VM_DEFINITIONS.validate_python(dict(definitions), strict=True)
        if not definitions:
            raise ValueError("vms: supply at least one VM definition")
        refs = subnet_refs or {}
        nsg_refs = nsg_refs or {}
        if nsg_refs.keys() - definitions.keys():
            raise ValueError("nsg_refs: provide NSGs only for defined VMs")
        for key, config in definitions.items():
            if config.subnet_key is not None and config.subnet_key not in refs:
                raise ValueError(f"vms.{key}.subnet_key: unknown subnet {config.subnet_key!r}")

        super().__init__("oci-modules:compute:VmGroup", name, {}, pulumi.ResourceOptions.merge(
            pulumi.ResourceOptions(protect=protect), opts,
        ))
        child = pulumi.ResourceOptions(parent=self)
        invoke = pulumi.InvokeOptions(parent=self)
        self.instances = {}
        image_catalog = {}
        shape_catalog = {}
        domains = {}
        looked_up_subnets = {}

        def place(config, compartment, path, prohibit_public_ip, subnet_domain):
            if prohibit_public_ip and config.assign_public_ip:
                raise ValueError(f"{path}.assign_public_ip: the selected subnet prohibits public IPs")
            domain = config.availability_domain or subnet_domain
            if config.availability_domain and subnet_domain and config.availability_domain != subnet_domain:
                raise ValueError(f"{path}.availability_domain: subnet is in {subnet_domain!r}")

            if domain:
                candidates = [domain]
            else:
                if compartment not in domains:
                    domains[compartment] = sorted(ad.name for ad in identity.get_availability_domains(
                        compartment_id=compartment, opts=invoke,
                    ).availability_domains)
                candidates = domains[compartment]
            for candidate in candidates:
                catalog_key = (compartment, config.shape, candidate)
                if catalog_key not in shape_catalog:
                    shape_catalog[catalog_key] = core.get_shapes(
                        compartment_id=compartment, availability_domain=candidate,
                        shape=config.shape, opts=invoke,
                    ).shapes
                for shape in shape_catalog[catalog_key]:
                    if shape.name == config.shape:
                        return _Placement(candidate, _shape_config(config, shape, path))
            raise ValueError(f"{path}.shape: {config.shape} is unavailable in {domain or 'the selected region'}")

        for key, config in definitions.items():
            path = f"vms.{key}"
            compartment = config.compartment_id or compartment_id
            if not compartment:
                raise ValueError(f"{path}.compartment_id: specify a compartment OCID or supply the stack default")
            keys = ssh_public_keys if config.ssh_public_keys is None else config.ssh_public_keys
            if "windows" not in config.operating_system.casefold() and not keys:
                raise ValueError(f"{path}.ssh_public_keys: specify one or more SSH public keys for this OS")
            if any(not key.strip() or "\n" in key or "\r" in key for key in keys):
                raise ValueError(f"{path}.ssh_public_keys: provide one public key per list element")
            metadata = {}
            if keys:
                metadata["ssh_authorized_keys"] = "\n".join(keys)
            if config.cloud_init is not None:
                metadata["user_data"] = pulumi.Output.secret(b64encode(config.cloud_init.encode()).decode("ascii"))

            selected = refs[config.subnet_key] if config.subnet_key is not None else config.subnet_id
            attached_nsgs = [*config.nsg_ids, *nsg_refs.get(key, ())]
            if isinstance(selected, SubnetRef):
                subnet_id = selected.id
                placement = place(config, compartment, path, selected.type == "private", None)
            elif isinstance(selected, str):
                subnet_id = selected
                if subnet_id not in looked_up_subnets:
                    looked_up_subnets[subnet_id] = core.get_subnet(subnet_id=subnet_id, opts=invoke)
                subnet = looked_up_subnets[subnet_id]
                placement = place(config, compartment, path, subnet.prohibit_public_ip_on_vnic, subnet.availability_domain)
            else:
                subnet_id = selected
                subnet = core.get_subnet_output(subnet_id=subnet_id, opts=invoke)

                def resolve(subnet_result, config=config, compartment=compartment, path=path):
                    return place(config, compartment, path, subnet_result.prohibit_public_ip_on_vnic,
                                 subnet_result.availability_domain)

                placement = subnet.apply(resolve)

            if attached_nsgs:
                if isinstance(selected, SubnetRef):
                    vcn_id = selected.vcn_id
                    if vcn_id is None:
                        vcn_id = core.get_subnet_output(subnet_id=subnet_id, opts=invoke).vcn_id
                else:
                    vcn_id = subnet.vcn_id
                attached_nsgs = [validate_nsg_vcn(nsg_id, vcn_id, f"{path}.nsg_ids[{index}]", invoke)
                                 for index, nsg_id in enumerate(attached_nsgs)]

            selector = [compartment, config.operating_system, config.operating_system_version]
            profile = (*selector, config.shape)
            if profile not in image_catalog:
                images = core.get_images(
                    compartment_id=compartment, operating_system=config.operating_system,
                    operating_system_version=config.operating_system_version, shape=config.shape,
                    state="AVAILABLE", sort_by="TIMECREATED", sort_order="DESC", opts=invoke,
                ).images
                image_catalog[profile] = next((image.id for image in images if not image.compartment_id), None)
            missing_image = (f"{path}: no compatible {config.operating_system} "
                             f"{config.operating_system_version} platform image for {config.shape}")
            preemptible = None
            replace_on_changes = ["sourceDetails.sourceId", "preemptibleInstanceConfig"]
            if config.preemptible is not None:
                preemptible = core.InstancePreemptibleInstanceConfigArgs(
                    preemption_action=core.InstancePreemptibleInstanceConfigPreemptionActionArgs(
                        type="TERMINATE", preserve_boot_volume=config.preemptible.preserve_boot_volume,
                    ),
                )
                replace_on_changes.extend(["shape", "shapeConfig"])
            replicas = {}
            for replica in range(1, config.count + 1):
                instance_name = f"{name}-{key}-{replica}"
                # Keep the chosen image on tag and shape changes. A new replica or OS
                # selection uses the newest platform image compatible with its shape.
                image = ImageSelection(instance_name, selector, image_catalog[profile], missing_image, child)
                image_source = core.InstanceSourceDetailsArgs(
                    source_type="image", source_id=image.image_id,
                    boot_volume_size_in_gbs=str(config.boot_volume_size_in_gbs) if config.boot_volume_size_in_gbs else None,
                    boot_volume_vpus_per_gb=str(config.boot_volume_vpus_per_gb) if config.boot_volume_vpus_per_gb else None,
                )
                instance = core.Instance(
                    instance_name, display_name=instance_name, compartment_id=compartment,
                    availability_domain=placement.availability_domain, shape=config.shape,
                    shape_config=placement.shape_config, source_details=image_source,
                    preemptible_instance_config=preemptible,
                    create_vnic_details=core.InstanceCreateVnicDetailsArgs(
                        subnet_id=subnet_id, assign_public_ip="true" if config.assign_public_ip else "false",
                        nsg_ids=attached_nsgs or None,
                    ),
                    metadata=metadata, defined_tags=config.defined_tags, freeform_tags=config.freeform_tags,
                    instance_options=core.InstanceInstanceOptionsArgs(are_legacy_imds_endpoints_disabled=True),
                    is_pv_encryption_in_transit_enabled=True if config.shape == _DEFAULT_SHAPE else None,
                    opts=pulumi.ResourceOptions.merge(child, pulumi.ResourceOptions(
                        replace_on_changes=replace_on_changes,
                    )),
                )
                replica_outputs = {
                    "id": instance.id, "subnet_id": subnet_id, "private_ip": instance.private_ip,
                    "public_ip": instance.public_ip.apply(lambda ip: ip or None) if config.assign_public_ip else None,
                }
                if config.block_volumes:
                    volume_outputs = {}
                    for volume_key, volume_config in config.block_volumes.items():
                        volume_name = f"{instance_name}/data/{volume_key}"
                        display_name = f"{instance_name}-{volume_key}"
                        volume = core.Volume(
                            volume_name, display_name=display_name, compartment_id=compartment,
                            availability_domain=placement.availability_domain,
                            size_in_gbs=str(volume_config.size_in_gbs), opts=child,
                        )
                        attachment = core.VolumeAttachment(
                            volume_name, display_name=display_name, instance_id=instance.id,
                            volume_id=volume.id, attachment_type=volume_config.attachment_type, opts=child,
                        )
                        volume_outputs[volume_key] = {"id": volume.id, "attachment_id": attachment.id}
                    replica_outputs["block_volumes"] = volume_outputs
                replicas[str(replica)] = replica_outputs
            self.instances[key] = replicas

        self.register_outputs({"instances": self.instances})
