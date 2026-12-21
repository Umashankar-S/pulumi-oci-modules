# OKE module

`Oke` creates an OCI Kubernetes Engine cluster, managed node pools, and the network or IAM resources selected by the inputs. Import `Oke`, `OkeConfig`, and `ExistingOkeNetwork` from `oci_modules`. See the [deployment guide](deployment.md#deploy-oke-v1) for subnet, routing and IAM prerequisites.

## What gets created

Supply a compartment, a supported Kubernetes version, and at least one named node pool. With other inputs omitted, the module creates a Basic IPv4 VCN-native cluster with a private API endpoint. Each named pool defaults to one on-demand managed worker.

| Area | Default behavior | What you can change |
| --- | --- | --- |
| Network | Create a VCN with private `api`, `workers`, and `pods` subnets, route tables, subnet security lists, and a service gateway. | Reuse an existing VCN and subnets, set CIDRs and routes, switch to Flannel, enable VCN-native dual stack, or allowlist a public API. Flannel uses an overlay and has no dedicated pod subnet. |
| NSGs | Create one NSG each for `api`, `workers`, and `pods` in VCN-native mode. Flannel creates `api` and `workers`. | Set API client and SSH sources, enable internet egress, or supply existing role NSGs and manage their rules. See [NSG rules](#nsg-rules). |
| Workers | Use an OCI-compatible image and on-demand capacity for each managed pool. | Set pool shape, size, placement, image, SSH keys, labels, and cloud-init. Enable preemptible capacity or autoscaling where supported. |
| Operator and workload access | Operator and workload load balancer roles are opt-in. | Enable a private operator VM or internal and public load balancer subnets and NSGs. Provision load balancers through Kubernetes Services. |
| IAM and add-ons | Use existing IAM grants and let OKE manage its essential add-ons. | Set managed IAM for supported features or enable OCI-managed add-ons on an Enhanced cluster. |

See [all cluster inputs](#cluster-configuration-inputs) and [examples](../README.md#oke-examples).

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

**Subnet defaults in create mode.** The module derives omitted standard role subnet IPv4 CIDRs from the first VCN CIDR when its prefix length is `/19` or shorter. For Flannel with the default private API, the generated `api` and `workers` subnets are private. Setting `internal_lb` or `public_lb` adds the corresponding load balancer subnet. Flannel pods use an overlay. Set `network.vcn.subnets.<role>.cidr` to choose a range explicitly. Supply an explicit CIDR for a custom worker subnet key or when the first VCN CIDR has a longer prefix. See the [Flannel subnet layout](#flannel-subnet-layout).

Existing subnet role keys include `api`, each pool's `worker_subnet`, and `pods` for VCN-native networking. Supply `operator`, `internal_lb`, and `public_lb` when their features are enabled. Role names for reused NSGs follow the corresponding OKE groups.

### Managed node pool inputs

| Field | Type | Default | Description |
| --- | --- | --- | --- |
| `size`, `shape` | integer ≥ 0, string | 1, `VM.Standard.E4.Flex` | Initial node count and OCI worker shape. |
| `preemptible` | object | None (on-demand) | Set to `{}` to request preemptible capacity in every placement of this pool. Optional `preserve_boot_volume` defaults to false. Select a supported worker shape. |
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

A node pool capacity change applies to new nodes as they are provisioned. Keep a separate on-demand pool for system workloads and use the [preemptible Flannel example](../examples/oke/flannel-preemptible.yaml) for the batch pool pattern. [OCI preemptible worker nodes](https://docs.oracle.com/en-us/iaas/Content/ContEng/Tasks/contengusingpreemptiblecapacity.htm)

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

## Topology

| Pod networking | API and worker subnets | Pod subnet | VCN ownership |
| --- | --- | --- | --- |
| Flannel IPv4 | Private by default. Set `api.public: true` with an explicit client allowlist for a public API. | Flannel overlay | New or existing |
| VCN-native IPv4 | Private by default. The API can use an allowlisted public endpoint. | Private regional pod subnet | New or existing |
| VCN-native dual stack | Public dual-stack API and worker subnets. The API endpoint defaults to private access. | Public regional dual-stack pod subnet | New or existing |

`internal_lb` adds a private load balancer subnet role, and `public_lb` adds a public one. In a dual-stack cluster, use the internal role for IPv4-only load balancers and a dual-stack public subnet for dual-stack load balancers. `operator` adds a private administration VM and subnet role. With `network.mode: existing`, supply the VCN and required subnet OCIDs. You can also supply role NSGs to reuse. See the [OKE network and IAM guide](deployment.md#deploy-oke-v1).

## Worker modes

| Mode | Configuration | Use |
| --- | --- | --- |
| Managed, on demand | Named entry under `node_pools` with `size` and `shape` | General workloads and the system pool. |
| Managed, preemptible | Set `node_pools.<pool>.preemptible` and choose a supported shape. | A separate pool for interruption-tolerant workloads. |
| Managed, autoscaled | Set `node_pools.<pool>.autoscale` and enable `addons.ClusterAutoscaler` on an Enhanced cluster. Keep a fixed pool with at least one worker. | Workloads whose node demand changes. |
| External self-managed workers | Set `iam.self_managed_nodes` on an Enhanced cluster to configure join permissions. Provision the workers separately. | Joining workers managed outside this module. |

See all [managed node pool inputs](#managed-node-pool-inputs), including availability domains, image selection, SSH keys, boot volumes, labels, and cloud-init.

### Flannel subnet layout

For [flannel.yaml](../examples/oke/flannel.yaml), the module derives these subnets from `10.50.0.0/16`.

| Subnet | Generated CIDR | Visibility |
| --- | --- | --- |
| `api` | `10.50.0.0/24` | Private |
| `workers` | `10.50.1.0/24` | Private |
| `internal_lb` | `10.50.3.0/24` | Private |
| `public_lb` | `10.50.4.0/24` | Public |

Uncomment `network.vcn.subnets` in the sample to choose the API and worker CIDRs explicitly.

### Schedule workloads on preemptible workers

[flannel-preemptible.yaml](../examples/oke/flannel-preemptible.yaml) keeps an on-demand system pool and labels the preemptible batch pool. Add the selector and toleration below to interruption-tolerant workloads that should run there. [OCI preemptible workers](https://docs.oracle.com/en-us/iaas/Content/ContEng/Tasks/contengusingpreemptiblecapacity.htm)

```yaml
nodeSelector:
  capacity: preemptible
tolerations:
  - key: oci.oraclecloud.com/oke-is-preemptible
    operator: Exists
```

### Private operator and load balancers

Use [flannel-operator-load-balancers.yaml](../examples/oke/flannel-operator-load-balancers.yaml) for a private API, an operator VM, a managed worker pool, and separate internal and public load balancer roles. The input uses `internal_lb` for the private load balancer.

| Traffic | Rules |
| --- | --- |
| Operator → API, TCP 6443 | The operator NSG permits egress to the API NSG. The API NSG permits ingress from the operator NSG. |
| Workers → API, TCP 6443 | The worker and API NSGs have their own paired rules. |
| SSH client → operator, TCP 22 | The operator NSG allows the configured private client CIDRs. Bring a routed private path to the operator subnet. |
| Operator → internal LB, TCP 80 | The operator subnet security list permits egress to the internal LB subnet. The internal LB NSG allows the operator subnet CIDR. |
| Approved public client → public LB, TCP 80 | The public LB NSG allows the configured listener CIDRs. Both LB NSGs use the worker NSG for backend traffic. |

From the OKE project directory, on a fresh configured stack:

```sh
cp flannel-operator-load-balancers.yaml flannel-operator-load-balancers.local.yaml
pulumi config set okeInputFile flannel-operator-load-balancers.local.yaml
pulumi config set --path 'sshPublicKeys[0]' "$(cat "$HOME/.ssh/id_ed25519.pub")"
pulumi preview --diff
```

Before previewing, edit the copied YAML with your Kubernetes version, routed SSH client CIDR, and public listener allowlist. The module creates the load balancer subnets and NSGs. Apply the [internal](../examples/oke/internal-service.yaml) or [public](../examples/oke/public-service.yaml) Kubernetes Service to provision each load balancer for your workload. Use the matching subnet and NSG IDs from `pulumi stack output oke --json`. [OKE workload Service setup](deployment.md#expose-a-kubernetes-service)

## Extensions and add-ons

On Enhanced clusters, `addons` accepts OCI-managed add-ons that are available for the selected Kubernetes version and region. The existing-VCN example exercises these add-ons.

| Add-on key | Purpose | Requirements |
| --- | --- | --- |
| `CertManager` | Manages Kubernetes certificates. | Enhanced cluster. |
| `KubernetesMetricsServer` | Supplies CPU and memory metrics to the Kubernetes metrics API. | Enable `CertManager` for its TLS dependency. |
| `ClusterAutoscaler` | Scales selected managed pools within their configured bounds. | Set pool bounds, keep a fixed system pool, and provide the required workload IAM. |

## NSG rules

The operator, internal load balancer, and public load balancer each get a separate NSG when enabled. Use `api.client_cidrs` for API access on TCP 6443, `worker_ssh_cidrs` and `operator.ssh_client_cidrs` for SSH, and each load balancer's `listeners` for workload access. Use the [operator and load balancers example](#private-operator-and-load-balancers) to see these inputs together.

For an additional NSG rule outside those inputs, create a `pulumi_oci.core.NetworkSecurityGroupSecurityRule` in the Pulumi program and target the relevant `oke.nsg_ids[role]` output. Subnet `ingress_rules` and `egress_rules` configure subnet security lists. When you supply an existing group via `network.nsg_ids`, manage that group's rules in the owning program.

## Key inputs and outputs

Set `kubernetes_version`, `cni`, `network.mode`, and the `node_pools` for the chosen topology. Basic is the default cluster type. Set `cluster_type: ENHANCED_CLUSTER` for managed add-ons. Set approved client CIDRs under `api.client_cidrs`. The stack exports the cluster ID, API endpoints, pool IDs, and role subnet and NSG IDs under `oke`. See the full [inputs](#cluster-configuration-inputs) and [outputs](#outputs).
