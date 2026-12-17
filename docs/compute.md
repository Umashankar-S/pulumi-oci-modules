# Compute module

`VmGroup` provisions named groups of OCI instances and their optional data volumes. Import `VmGroup` and `VmConfig` from `oci_modules.compute`.

## Constructor inputs

| Input | Type | Default | Description |
| --- | --- | --- | --- |
| `name` | string | Required | Pulumi logical name and instance name prefix. |
| `definitions` | map of `VmConfig` | Required | Named VM groups. Use `load_config(path).vms` for a YAML or JSON file with a top-level `vms` key. |
| `subnet_refs` | map of `SubnetRef` or `Input[str]` | None | Resolves each group's `subnet_key`. Accepts `Vcn.subnets` or a map of subnet OCIDs and Pulumi outputs. |
| `nsg_refs` | map of lists of `Input[str]` | None | Additional NSG OCIDs by VM group. |
| `compartment_id` | string | None | Fallback when the VM entry omits its compartment OCID. |
| `ssh_public_keys` | sequence of strings | Empty | Fallback SSH public keys. |
| `protect` | bool | True | Deletion protection. |
| `opts` | `pulumi.ResourceOptions` | None | Pulumi resource options. |

## Configuration inputs

| Field | Type | Default | Description |
| --- | --- | --- | --- |
| `subnet_key`, `subnet_id` | string each | Exactly one required | Key in `subnet_refs` or existing subnet OCID. |
| `compartment_id` | string | Constructor default | OCI compartment for the VM and volumes. |
| `nsg_ids` | list of strings | Empty | Existing NSG OCIDs from the selected subnet's VCN. |
| `assign_public_ip` | bool | False | Request a public IPv4 address on a subnet that permits it. |
| `count` | integer ≥ 1 | 1 | Number of replicas. |
| `shape` | string | `VM.Standard.E6.Flex` | OCI instance shape. |
| `ocpus`, `memory_in_gbs` | positive numbers | Shape-dependent | For `VM.Standard.E6.Flex`, the defaults are 1 OCPU and 16 GB. Fixed shapes use their built-in sizing. |
| `operating_system`, `operating_system_version` | string each | `Oracle Linux`, `"8"` | Platform image selector for new replicas. |
| `availability_domain` | string | Auto | Uses the subnet placement or the first eligible domain. |
| `boot_volume_size_in_gbs`, `boot_volume_vpus_per_gb` | integers | Provider defaults | Size 50–32768 GB. Performance 10–120 in increments of 10. |
| `block_volumes` | map of objects | Empty | Each entry requires `size_in_gbs` (50–32768). `attachment_type` defaults to `paravirtualized` and also accepts `iscsi`. |
| `ssh_public_keys`, `cloud_init` | list of strings, string | Constructor keys, None | Instance access keys and inline cloud-init user data. Linux VMs require at least one effective public key. |
| `defined_tags`, `freeform_tags` | map of strings each | None | OCI resource tags. |

## Outputs

| Attribute | Description |
| --- | --- |
| `instances.<group>.<replica>.id` | Instance OCID. Replica keys are strings starting at `"1"`. |
| `instances.<group>.<replica>.subnet_id` | Selected subnet OCID. |
| `instances.<group>.<replica>.private_ip`, `public_ip` | Instance IPv4 addresses. The public IP is nullable. |
| `instances.<group>.<replica>.block_volumes.<key>` | `id` and `attachment_id` for each configured data volume. |

See [Compute examples](../examples/compute/) for standalone deployments.
