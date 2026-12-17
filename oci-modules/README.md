# OCI Network, Compute, and OKE modules

This directory is a separate Pulumi Python project. Use a new stack for this project and run the commands from this directory. The [module requirements](../requirements.md) define the expected behavior. See the [Git install instructions](../README.md#install-from-git) and the [Network](../docs/network.md), [Compute](../docs/compute.md), and [OKE](../docs/oke.md) input/output references.

## Deploy OKE v1

Run OKE from this Pulumi project or import `Oke` and `OkeConfig` from `oci_modules` in your own Pulumi Python program. The [OKE v1 requirements](oke/requirements.md) describe the supported scope. A separate stack is useful for managing OKE independently of any existing VCN and VM example resources.

| Topology | API and workers | Pods | Workload exposure |
| --- | --- | --- | --- |
| Flannel, IPv4 | Private subnets by default. An allowlisted public API uses a public subnet. | Flannel overlay CIDR | Optional internal and public load balancer subnets |
| VCN-native, IPv4 | Private subnets by default. An allowlisted public API uses a public subnet. | Private regional pod subnet | Optional internal and public load balancer subnets |
| VCN-native, IPv4 and IPv6 | API and workers use public dual-stack subnets. API access defaults to approved private sources. | Public regional dual-stack pod subnet | Public dual-stack load balancer subnet or explicitly IPv4-only internal load balancer |

For dual stack, use an IPv6-enabled VCN and public dual-stack subnets for the API, workers, pods and any dual-stack load balancer. OCI also requires a compatible Kubernetes version and OKE worker image. The optional operator stays on a private subnet and can reach the API over private IPv4. API exposure has separate controls for public IPv4 assignment, client CIDRs, IPv6 routes and security rules. Validate both families when using a public subnet with private API access. [OCI dual-stack requirements](https://docs.oracle.com/en-us/iaas/Content/ContEng/Tasks/conteng_ipv4-and-ipv6.htm)

OKE can assign a public IPv4 address to a managed worker on a public dual-stack subnet. The node pool configuration used by this module has no per-worker public IP switch. To restrict inbound reachability, limit NSG ingress to approved sources and omit the Internet Gateway route from the worker subnet. The eval uses outbound IPv4 through a NAT gateway.

Provision a new network or supply an existing VCN and role subnet OCIDs. In an existing VCN, use `network.nsg_ids` to supply caller-owned NSGs by role. The module creates groups for enabled roles whose IDs are omitted. Reused groups and subnet security lists need the OCI rule set, including reciprocal rules to new groups where those roles communicate. Coordinate those rules with the network owner before deploying, using approved subnet CIDRs when a peer NSG ID does not yet exist. OCI applies NSG and security-list rules together. Check the effective API ingress against the configured allowlist. [Terraform OKE NSG options](https://oracle-terraform-modules.github.io/terraform-oci-oke/guide/network_nsgs.html) · [OCI network requirements](https://docs.oracle.com/en-us/iaas/Content/ContEng/Concepts/contengnetworkconfig.htm)

### Select a configuration

| Example | What to supply for your environment |
| --- | --- |
| [New IPv4 Flannel network](oke/examples/flannel.yaml) | Set your private API and internal listener CIDRs and your public listener CIDRs. The worker pool demonstrates [cloud-init](oke/examples/worker-cloud-init.sh). |
| [Existing IPv4 VCN-native network](oke/examples/vcn-native-existing.json) | Replace the compartment, VCN and subnet OCIDs, source CIDRs, and IAM policy scope. The Enhanced example enables Certificate Manager, Metrics Server and Cluster Autoscaler. It creates the role NSGs unless you supply `network.nsg_ids`. |
| [New VCN-native dual-stack network](oke/examples/vcn-native-dual-stack.yaml) | Select non-overlapping IPv4/IPv6 prefixes and reachable administrative source CIDRs. This example uses ULA and private API access. It requires permission to manage the cluster's IPv6 IAM policy or an equivalent pre-provisioned policy. |

YAML and JSON use the same schema. Set `cluster_name` to change the display name in OCI. A managed pool accepts inline `cloud_init` or `cloud_init_path` relative to its configuration file. Preserve Oracle's OKE bootstrap steps in the script. A change applies at first boot of a new worker. To roll out an update, replace workers during a maintenance window or use OKE node cycling on Enhanced clusters. [OCI managed-node cloud-init](https://docs.oracle.com/en-us/iaas/Content/ContEng/Tasks/contengusingcustomcloudinitscripts.htm) · [Updating managed node pools](https://docs.oracle.com/en-us/iaas/Content/ContEng/Tasks/contengmodifyingnodepool.htm)

### Preview and connect

Set up the Python environment and select a Pulumi backend using the steps in [Preview the example](#preview-the-example). From this directory, configure and preview an OKE stack.

```sh
pulumi stack init oke-dev
pulumi config set oci:region '<region>'
pulumi config set compartmentId '<default-compartment-ocid>'
pulumi config set okeInputFile oke/examples/flannel.yaml
pulumi preview --diff
```

`okeInputFile` selects the OKE deployment. Set `inputFile` explicitly if the same stack should also use a standalone base module configuration. The OKE component accepts an `ExistingOkeNetwork` containing VCN and role subnet Pulumi outputs from a separate Network component in the same program. `protectResources` defaults to `true` and protects resources from deletion or replacement. Review the preview before applying it with `pulumi up`.

Select independent `cluster_compartment_id` and `network_compartment_id` as needed. For `iam.mode: managed`, the deployer needs permission to create policies in `iam.policy_compartment_id`. Choose a common ancestor, such as the tenancy, when a policy covers different compartments. The module scopes cluster runtime permissions to the cluster and enabled features. For `iam.mode: existing`, have an administrator establish the required grants before deployment. The `oke.required_iam_statements` output provides the cluster-scoped statements once its OCID is available. The deployer needs separate provisioning and read permissions for the target VCN, subnets, route tables, security lists and NSGs. When OCI reports an authorization error shortly after a policy was created, confirm the scope and wait for propagation before rerunning the update. [OKE IAM permissions](https://docs.oracle.com/en-us/iaas/Content/Identity/policyreference/contengpolicyreference.htm) · [VCN-native and cross-compartment IAM](https://docs.oracle.com/en-us/iaas/Content/ContEng/Concepts/contengpodnetworking_topic-OCI_CNI_plugin.htm)

Cluster Autoscaler uses the `kube-system/cluster-autoscaler` workload identity. Its runtime policy includes `manage cluster-node-pools` and `manage instance-family` in the pool compartment, `read virtual-network-family` in the network compartments, and `use subnets`, `use vnics`, and `inspect compartments` in the pool and network compartments. The VCN-native dual-stack policy includes `use ipv6s` for the cluster principal in the network compartments. [Cluster Autoscaler IAM](https://docs.oracle.com/en-us/iaas/Content/ContEng/Tasks/contengusingclusterautoscaler_topic-Working_with_Cluster_Autoscaler_as_Cluster_Add-on.htm)

For externally provisioned self-managed workers joining an Enhanced cluster, set `iam.self_managed_nodes.dynamic_group` to a group name, a domain-qualified name, or a dynamic group OCID. Review group membership before granting join access. In managed IAM mode, Pulumi adds only `CLUSTER_JOIN` for that group, limited to the specific cluster. In existing IAM mode, the statement is available in `oke.required_iam_statements`.

```yaml
iam:
  mode: managed
  self_managed_nodes:
    dynamic_group: OracleIdentityCloudService/example-worker-group
```

To create a dedicated group, supply `iam.self_managed_nodes.instance_ids` with the external worker instance OCIDs and set `iam.tenancy_id` in managed IAM mode. The deployer needs permission to create dynamic groups. The matching rule includes only the supplied instances. OKE managed pools join through OKE, and the module continues to provision managed pools. [Self-managed node join policy](https://docs.oracle.com/en-us/iaas/Content/ContEng/Tasks/contengdynamicgrouppolicyforselfmanagednodes.htm)

The private API needs an approved source and a reachable path into the VCN. Use a machine on that network or enable the optional `operator` and provide `ssh_client_cidrs` plus an SSH public key in `operator.ssh_public_keys` or the stack's `sshPublicKeys`. Place the operator behind existing VPN or peering. Use `operator.cloud_init` to install tools from your approved package sources, and set `operator.internet_egress: true` if its bootstrap requires internet HTTPS. Set `operator.instance_principal: true` and `iam.tenancy_id` to request a managed operator dynamic group and OCI access policy. Configure the operator's credentials or instance-principal access and Kubernetes RBAC separately.

```sh
oci ce cluster create-kubeconfig \
  --cluster-id '<oke.cluster_id>' --region '<region>' \
  --kube-endpoint PRIVATE_ENDPOINT --token-version 2.0.0 --file "$HOME/.kube/oke-config"
kubectl --kubeconfig "$HOME/.kube/oke-config" get nodes
```

Use `PUBLIC_ENDPOINT` if you enabled public IPv4 access and are connecting from an allowed client. [OCI kubeconfig and cluster access](https://docs.oracle.com/en-us/iaas/Content/ContEng/Tasks/contengdownloadkubeconfigfile.htm)

### Expose a Kubernetes Service

Set `internal_lb` or `public_lb` and its listener protocol, port and allowed client CIDRs in the OKE configuration. Substitute the matching role OCIDs from `pulumi stack output oke --json` in the [internal Service example](oke/examples/internal-service.yaml) or [public Service example](oke/examples/public-service.yaml). Match the Service selector and target port to your workload. Both examples use managed VM nodes as backends and `None` for OCI security rule management. For public dual-stack access, use a public dual-stack load balancer subnet with an internet-routable IPv6 prefix and configure allowed IPv6 clients and dual-stack IP families on the Service. [OKE Service annotations and address families](https://docs.oracle.com/en-us/iaas/Content/ContEng/Tasks/contengconfiguringloadbalancersnetworkloadbalancers-subtopic.htm)

Use a registry reachable from the worker subnet. For example, use regional OCIR over OSN, or set `worker_internet_egress: true` when workers must pull from a public registry.

## Preview the example

Set up the Pulumi CLI and OCI authentication using the [prerequisites](../pre-requisties.md). Select a region and compartment where your OCI identity can list networking and Compute resources and where the required shape is offered.

```sh
python3.12 -m venv venv
venv/bin/python -m pip install -r requirements.txt
```

Choose the backend and initialize or select the stack before configuring OCI.

### Use a shared OCI Object Storage backend

For a complete manual OKE deployment with an existing bucket, see the [OKE Object Storage runbook](oke/object-storage-runbook.md).

Use an existing private bucket. Configure an AWS SDK credentials profile (for example, `oci-pulumi-state`) with your OCI Customer Secret Key's access key and secret. Use the bucket's OCI region and Object Storage namespace in the backend URL. Provide the stack's passphrase with `PULUMI_CONFIG_PASSPHRASE_FILE` if you want to skip the interactive prompt. [OCI S3-compatible access](https://docs.oracle.com/en-us/iaas/Content/Object/Tasks/s3compatibleapi.htm) · [Pulumi self-managed backends](https://www.pulumi.com/docs/iac/operations/stack-management/using-a-diy-backend/)

```sh
export AWS_PROFILE=oci-pulumi-state
export PULUMI_BACKEND_URL='s3://<bucket>?region=<bucket-region>&endpoint=<namespace>.compat.objectstorage.<bucket-region>.oci.customer-oci.com&s3ForcePathStyle=true'
pulumi login "$PULUMI_BACKEND_URL"
pulumi stack init modules-dev
```

Run `pulumi stack select modules-dev` when joining a stack that already exists in the bucket. If `modules-dev` already exists in the local backend and you want to move it, log in to the bucket and run `pulumi stack migrate 'file://~' modules-dev` in place of `stack init`. Migration requires Pulumi CLI v3.254.0 or later. Use the shared backend for subsequent updates after migrating. [Pulumi state migration](https://www.pulumi.com/docs/iac/concepts/state-and-backends/#migrating-between-state-backends)

For a local-only stack, use `pulumi login --local` and then `pulumi stack init modules-dev`. Unset `PULUMI_BACKEND_URL` first if it points to the bucket.

### Configure the stack and preview

```sh
pulumi config set oci:region '<region>'
pulumi config set compartmentId '<compartment-ocid>'
pulumi config set --path 'sshPublicKeys[0]' "$(cat ~/.ssh/oci-pulumi-vm.pub)"
pulumi config set inputFile example.sample.yaml
pulumi preview --diff
```

Review the resource changes before running `pulumi up`. The example has a `10.50.0.0/16` VCN with two private subnets and one public subnet. The edge VM requests a public IP. Generated security lists allow same-subnet ICMP and TCP `22` egress, plus private HTTPS egress to OSN where routed. Add explicit ingress rules to receive SSH connections.

### VCN input

| Field | Behavior |
| --- | --- |
| `cidrs` | Defaults to `["10.50.0.0/16"]` |
| `subnets.<key>` | Requires `cidr`. Accepts `type`, `display_name`, and `dns_label`. Set a VCN `dns_label` to use subnet DNS labels. |
| `gateways` | `internet.enabled`, `nat.enabled`, and `service.enabled` default to `true` and are conditional on subnet types. `drg.mode` accepts `disabled`, `create`, or `attach`. Attach requires `drg.existing_drg_id`. |
| `route_tables.<key>.rules` | List of `destination`, optional `destination_type`, `target`, and optional `description` |
| Subnet routing | Set `route_table_key` or `route_table_id` for a shared or existing table. For a generated table, use `route_rules` and set `default_routes: false` to supply all routes yourself. |
| `security_lists.<key>` | `ingress` and `egress` lists. Set `security_list_keys` or `security_list_ids` on a subnet to attach them. |
| Subnet security rules | `ingress_rules` and `egress_rules` append rules to a subnet's generated security list. |

Module-managed gateway keys are `internet`, `nat`, `service`, and `drg`. To use the regional service label, set `destination: osn` and `destination_type: SERVICE_CIDR_BLOCK`. For DRG routing, supply destination CIDRs and a `drg` target in the appropriate table. Custom security lists contain the exact rules you declare. Set `protocol` to an OCI protocol string, such as `"6"` for TCP, and use `source` for ingress or `destination` for egress. Optional fields include `source_type` or `destination_type`, `source_ports` and `destination_ports` with `min` and `max`, `icmp_options`, `stateless`, and `description`.

Generated route tables and security lists use the first eight characters of the subnet display name (or subnet key) followed by `-rt` or `-sl`. For example, `application-private` gives `applicat-rt` and `applicat-sl`. Pulumi uses the full logical key to preserve the resource identities.

To attach an existing DRG, add `vcn.gateways.drg` with `mode: attach` and your `existing_drg_id` to a copy of [example.sample.yaml](example.sample.yaml). This attaches the VCN. Add explicit DRG route rules if the subnets need to reach destinations through it.

### VM input

| Field | Behavior |
| --- | --- |
| `subnet_key` or `subnet_id` | Exactly one is required for each VM entry. A key references a VCN output, and an OCID is looked up in OCI. |
| `count` and `assign_public_ip` | Default to `1` and `false`. Only public subnets allow a public IP. |
| `shape`, `ocpus`, and `memory_in_gbs` | Default to `VM.Standard.E6.Flex`, 1 OCPU, and 16 GB. A fixed shape uses its predefined sizing. |
| `operating_system` and `operating_system_version` | Default to `Oracle Linux` and `"8"`. New replicas resolve the newest compatible platform image. |
| `availability_domain` | Defaults to the subnet's availability domain when present, or the first eligible domain by name. |
| Boot, access, and tags | Set `boot_volume_size_in_gbs`, `boot_volume_vpus_per_gb`, `ssh_public_keys`, `cloud_init`, `defined_tags`, or `freeform_tags`. |
| `block_volumes.<key>` | Optional separate data block volume for each VM replica. Set `size_in_gbs` and optionally `attachment_type` to `paravirtualized` (default) or `iscsi`. |

The `compartment_id` can be set per VM and on the VCN. If the entry omits it, the example project uses the stack's `compartmentId`. Linux instances use the stack's `sshPublicKeys` when a VM entry omits `ssh_public_keys`.

The `block_volumes` entry under `vms.edge` adds a data volume and an attachment without replacing the VM. The volume and attachment inherit deletion protection. A change to the attachment type requires replacing the attachment. Handle guest filesystem formatting and mounting separately. [OCI block volumes](https://docs.oracle.com/en-us/iaas/Content/Block/Tasks/creatingavolume.htm) · [Pulumi OCI volume attachments](https://www.pulumi.com/registry/packages/oci/api-docs/core/volumeattachment/)

You can also use JSON and leave out `vcn` to provision VMs on an existing subnet.

```json
{
  "vms": {
    "worker": {
      "subnet_id": "ocid1.subnet.oc1.iad.example",
      "count": 2
    }
  }
}
```

From another Pulumi Python program with the package installed, you can call either component directly. Pass an upstream Pulumi subnet ID as a value in `subnet_refs` to resolve its placement and public IP policy after the subnet exists.

```python
from oci_modules import Vcn, VmGroup, load_config

inputs = load_config("example.sample.yaml")
network = Vcn("network", inputs.vcn, compartment_id=compartment_id)
compute = VmGroup("compute", inputs.vms, subnet_refs=network.subnets,
                  compartment_id=compartment_id, ssh_public_keys=[public_key])
```

## Changes and deletion protection

Both components protect their resources by default. Logical keys and replica numbers determine resource identity. Changing tags or reordering entries preserves identities. A VM retains its selected boot image in stack state, so new platform-image releases do not change existing instances. An explicit OS change that selects a different image requires replacement.

Run `pulumi preview --diff` before applying changes. A tag-only edit should show an in-place update. To intentionally replace or remove a protected resource, unprotect the specific Pulumi URN with `pulumi state unprotect '<urn>'` and review the new preview. To intentionally tear down the whole example stack, first set `protectResources` to `false` and apply that protection change by itself. Then run a destroy preview before applying the teardown.

## Local verification

Run `venv/bin/python -m unittest -v` from this directory. The tests use Pulumi mocks and require no OCI credentials.
