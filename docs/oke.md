# OKE module

`Oke` creates an OCI Kubernetes Engine cluster, managed node pools, and the network or IAM resources selected by the inputs. Import `Oke`, `OkeConfig`, and `ExistingOkeNetwork` from `oci_modules`. See the [deployment guide](../oci-modules/README.md#deploy-oke-v1) for subnet, routing and IAM prerequisites.

## Constructor inputs

| Input | Type | Default | Description |
| --- | --- | --- | --- |
| `name` | string | Required | Pulumi logical name and fallback OCI cluster name. |
| `config` | `OkeConfig` | Required | Cluster settings. Use `load_oke_config(path)` to read YAML or JSON and resolve relative cloud-init paths. |
| `compartment_id` | string | None | Fallback cluster compartment. The network compartment falls back to the nested VCN compartment, then to the cluster compartment. |
| `existing_network` | `ExistingOkeNetwork` | None | Python input for existing mode. Accepts `vcn_id: Input[str]` and `subnet_ids: Mapping[str, Input[str]]`, including outputs from another component. |
| `ssh_public_keys` | sequence of strings | Empty | Fallback keys for managed workers and the operator VM. |
| `protect` | bool | True | Deletion protection. |
| `opts` | `pulumi.ResourceOptions` | None | Pulumi resource options. |

## Cluster configuration inputs

| Field | Type | Default | Description |
| --- | --- | --- | --- |
| `kubernetes_version` | string | Required | Regional OKE patch version in `v1.MINOR.PATCH` format. |
| `node_pools` | map of objects | Required | At least one managed node pool. |
| `cluster_name` | string | Component name | OCI cluster display name. |
| `cluster_type` | string | `BASIC_CLUSTER` | Use `ENHANCED_CLUSTER` for managed add-ons or self-managed worker join grants. |
| `cluster_compartment_id`, `network_compartment_id` | OCID strings | See constructor | Per-resource compartment overrides. |
| `cni` | string | `OCI_VCN_IP_NATIVE` | Also accepts `FLANNEL_OVERLAY`. |
| `ip_families` | list of strings | `[IPv4]` | VCN-native supports `[IPv4, IPv6]` with Kubernetes 1.29 or later and a compatible regional image. |
| `flannel_pods_cidr`, `services_cidr` | IPv4 CIDR each | OCI defaults | Pod override is for Flannel. OKE assigns service CIDRs for dual stack. |
| `api.public`, `api.client_cidrs` | bool, list of CIDRs | False, empty | Public IPv4 assignment and permitted clients for TCP 6443. Public mode requires an explicit allowlist. |
| `worker_ssh_cidrs` | list of CIDRs | Empty | Approved worker SSH sources. |
| `worker_internet_egress`, `pod_internet_egress` | bool each | False | Internet egress for workers and VCN-native pods. |
| `network.mode` | `create\|existing` | `create` | Select creation or reuse. |
| `network.vcn` | `VcnConfig` | Generated | Optional [Network configuration](network.md#configuration-inputs) overrides in create mode. |
| `network.vcn_id`, `network.subnet_ids` | string, map of strings | None, empty | VCN OCID and role subnet OCIDs in existing mode when no Python reference is supplied. |
| `network.nsg_ids` | map of strings | Empty | Role NSG OCIDs to reuse in existing mode. Missing groups are created by the module. |
| `internal_lb`, `public_lb` | object each | None | Configure workload roles. `listeners` is a map whose entries require `port` (1–65535) and a nonempty list of `client_cidrs`. `protocol` defaults to `tcp` and also accepts `udp`. |
| `operator` | object | None | Optional private operator VM. Requires `ssh_client_cidrs`. Accepts `ssh_public_keys`, `shape` (default `VM.Standard.E6.Flex`), `ocpus`, `memory_in_gbs`, `boot_volume_size_in_gbs`, `cloud_init`, `internet_egress` (false), `instance_principal` (false), and tags. |
| `addons` | map of objects | Empty | OCI add-on names mapped to `enabled` (true), `version` (OCI default), and string `configurations` (empty). Metrics Server requires Certificate Manager. |
| `iam.mode` | `existing\|managed` | `existing` | Use caller-managed permissions or create the required policies. |
| `iam.policy_compartment_id`, `iam.tenancy_id` | OCID strings | None | Optional policy scope and tenancy for managed dynamic groups. |
| `iam.self_managed_nodes` | object | None | An Enhanced cluster can grant join access to external workers. Supply an existing `dynamic_group` or `instance_ids` for a dedicated managed group. |
| `defined_tags`, `freeform_tags` | map of strings each | None | OCI cluster tags. |

Existing subnet role keys include `api`, each pool's `worker_subnet`, and `pods` for VCN-native networking. Supply `operator`, `internal_lb`, and `public_lb` when their features are enabled. Role names for reused NSGs follow the corresponding OKE groups.

### Managed node pool inputs

| Field | Type | Default | Description |
| --- | --- | --- | --- |
| `size`, `shape` | integer ≥ 0, string | 1, `VM.Standard.E4.Flex` | Initial node count and OCI worker shape. |
| `ocpus`, `memory_in_gbs` | positive number each | Shape-dependent | Flex shape sizing. |
| `worker_subnet` | string | `workers` | Role key for the worker subnet. |
| `availability_domains` | list of strings | Empty (automatic) | OCI worker placement domains. |
| `image_id` | string | Automatic | OCI worker image OCID. |
| `boot_volume_size_in_gbs` | integer 50–32768 | OCI default | Worker boot volume size. |
| `ssh_public_keys`, `labels` | list of strings, map of strings | Empty | Key override and initial Kubernetes node labels. |
| `max_pods_per_node` | integer 1–256 | Automatic | VCN-native pod placement limit. |
| `cloud_init`, `cloud_init_path` | string each | None | Choose inline cloud-init or a script path relative to the input file. |
| `autoscale` | object | None | Requires `min_size` and `max_size`, the Cluster Autoscaler add-on, and a fixed-size pool with at least one worker. |
| `defined_tags`, `freeform_tags` | map of strings each | None | OCI node pool tags. |

## Outputs

| Attribute | Description |
| --- | --- |
| `cluster_id`, `kubernetes_version` | Cluster OCID and effective Kubernetes version. |
| `endpoints` | Map with nullable `private`, `public`, and `ipv6` endpoints. |
| `node_pool_ids`, `addon_ids` | OCID maps keyed by pool and add-on name, respectively. |
| `vcn_id`, `subnet_ids`, `nsg_ids` | VCN OCID and resource ID maps keyed by role. |
| `operator` | Optional operator with the [Compute replica fields](compute.md#outputs). |
| `iam` | OCIDs for the policies and dynamic groups created for enabled features. |
| `iam_statements` | Cluster runtime policy statements. The example stack exports this value as `oke.required_iam_statements`. |

See [OKE examples](../examples/oke/) and [seven acceptance scenarios](../evals/oke/).
