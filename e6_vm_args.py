"""Compute launch inputs matching the successful E6 Terraform configuration."""

import pulumi
import pulumi_oci as oci


def e6_vm_args(compartment_id: str, availability_domain: str,
               subnet_id: pulumi.Input[str], image_id: str) -> oci.core.InstanceArgs:
    plugins = {
        "WebLogic Management Service": "DISABLED",
        "Vulnerability Scanning": "DISABLED",
        "Oracle Java Management Service": "DISABLED",
        "OS Management Hub Agent": "DISABLED",
        "Management Agent": "DISABLED",
        "Fleet Application Management Service": "DISABLED",
        "Custom Logs Monitoring": "ENABLED",
        "Compute RDMA GPU Monitoring": "DISABLED",
        "Compute Instance Run Command": "ENABLED",
        "Compute Instance Monitoring": "ENABLED",
        "Compute HPC RDMA Auto-Configuration": "DISABLED",
        "Compute HPC RDMA Authentication": "DISABLED",
        "Cloud Guard Workload Protection": "ENABLED",
        "Block Volume Management": "DISABLED",
        "Bastion": "DISABLED",
    }
    return oci.core.InstanceArgs(
        compartment_id=compartment_id,
        availability_domain=availability_domain,
        display_name="app-vm-instance",
        defined_tags={"Oracle-Tags.TimeToLiveDays": "14"},
        shape="VM.Standard.E6.Flex",
        shape_config={"memory_in_gbs": 16, "ocpus": 1, "resource_management": "STATIC"},
        source_details={"source_type": "image", "source_id": image_id},
        create_vnic_details={
            "subnet_id": subnet_id,
            "assign_public_ip": "true",
            "assign_ipv6ip": False,
            "assign_private_dns_record": True,
        },
        instance_options={"are_legacy_imds_endpoints_disabled": True},
        is_pv_encryption_in_transit_enabled=True,
        platform_config={"type": "AMD_VM", "is_symmetric_multi_threading_enabled": True},
        availability_config={"recovery_action": "RESTORE_INSTANCE"},
        agent_config={
            "is_management_disabled": False,
            "is_monitoring_disabled": False,
            "plugins_configs": [
                {"name": name, "desired_state": state} for name, state in plugins.items()
            ],
        },
    )
