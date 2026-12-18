# OKE examples

Run these examples from the [Pulumi project](../../oci-modules/Pulumi.yaml) in `oci-modules`. Each configuration selects the OKE cluster, worker pools, and network resources for one stack.

See the [OKE module reference](../../docs/oke.md) for supported topologies and all inputs and outputs.

## Examples

| Configuration | Creates or uses | What to configure |
| --- | --- | --- |
| [flannel.yaml](flannel.yaml) | New IPv4 VCN, private API and workers, and internal and public load balancer subnets. | Approved API and listener CIDRs. |
| [flannel-preemptible.yaml](flannel-preemptible.yaml) | New IPv4 VCN with an on-demand system pool and a preemptible managed pool. | Private API access and available preemptible shape. |
| [vcn-native-existing.json](vcn-native-existing.json) | Existing IPv4 VCN, Enhanced add-ons, and autoscaling. | Compartment, VCN, and role subnet OCIDs. Set the IAM policy scope and approved API CIDRs. |
| [vcn-native-dual-stack.yaml](vcn-native-dual-stack.yaml) | New IPv4/IPv6 VCN, VCN-native networking, and a private API. | Routed IPv4/IPv6 client CIDRs and the required IPv6 IAM permissions. |
| [object-storage.yaml](object-storage.yaml) | Private Flannel cluster with one managed pool. | Select an [OCI Object Storage backend](#store-state-in-oci-object-storage). |

## 1. Prepare the Flannel configuration

Install the package and prepare OCI access using the [shared prerequisites](../../pre-requisties.md). From the repository root, make a local copy of the input. Keep it beside the original so it can find [worker-cloud-init.sh](worker-cloud-init.sh).

```sh
cd oci-modules
cp ../examples/oke/flannel.yaml ../examples/oke/flannel.local.yaml
```

Edit `flannel.local.yaml`. Select an OKE Kubernetes patch offered in your region, use a VCN CIDR that fits your network, and set the API and listener CIDRs to your approved client ranges. Plan a private route from your API client to the cluster. See [OCI access and IAM setup](../../oci-modules/README.md#preview-and-connect).

## 2. Create a stack and preview

For local state, run `pulumi login --local`. For shared state, [select an OCI Object Storage backend](#store-state-in-oci-object-storage) first. Then run from `oci-modules`:

```sh
pulumi stack init oke-flannel
pulumi config set oci:region '<region>'
pulumi config set compartmentId '<compartment-ocid>'
pulumi config set okeInputFile ../examples/oke/flannel.local.yaml
```

After setting [OCI authentication](../../pre-requisties.md#4-configure-oci-provider-authentication), run `pulumi preview --diff`.

Review the preview for the VCN, four subnets, private API endpoint, and one managed node pool. Use a fresh stack for another topology and set `okeInputFile` to its configured input.

## 3. Deploy and verify

After reviewing the preview, apply the stack and read its outputs.

```sh
pulumi up
pulumi stack output oke --json
```

From an approved source with a route to the private API, generate a kubeconfig using `cluster_id` from the outputs and check that the workers are ready.

```sh
oci ce cluster create-kubeconfig \
  --cluster-id '<cluster-id>' --region '<region>' \
  --kube-endpoint PRIVATE_ENDPOINT --token-version 2.0.0 --file "$HOME/.kube/oke-flannel"
kubectl --kubeconfig "$HOME/.kube/oke-flannel" get nodes
```

To expose a workload, use the [internal Service](internal-service.yaml) or [public Service](public-service.yaml) manifest. Fill in the matching subnet and NSG OCIDs from the stack and set the selector to match your workload. See [deletion protection](../../oci-modules/README.md#changes-and-deletion-protection) before removing an example stack.

## Store state in OCI Object Storage

Use an existing private bucket and an AWS credentials profile configured with an OCI Customer Secret Key. The profile needs access to list the bucket prefix and read, write, and delete Pulumi state and lock objects. [OCI S3 compatibility](https://docs.oracle.com/en-us/iaas/Content/Object/Tasks/s3compatibleapi.htm) · [Pulumi backend permissions](https://www.pulumi.com/docs/iac/operations/stack-management/using-a-diy-backend/#required-permissions)

After preparing the Python environment in step 1, copy the Object Storage example and select the backend before creating the stack. Choose a fresh prefix for this deployment. The bucket region can differ from the OKE region.

```sh
cp ../examples/oke/object-storage.yaml ../examples/oke/object-storage.local.yaml

bucket='<private-bucket-name>'
bucket_region='<bucket-region>'
namespace='<object-storage-namespace>'
prefix='pulumi-oke-examples/<unique-deployment-prefix>'
unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN
export AWS_PROFILE='<oci-s3-credentials-profile>'
export PULUMI_BACKEND_URL="s3://${bucket}/${prefix}?region=${bucket_region}&endpoint=${namespace}.compat.objectstorage.${bucket_region}.oci.customer-oci.com&s3ForcePathStyle=true"

pulumi login "$PULUMI_BACKEND_URL"
pulumi whoami --verbose
```

Confirm the backend URL, then follow steps 2 and 3 with a fresh stack and `../examples/oke/object-storage.local.yaml` as `okeInputFile`. Edit the copied YAML for your OKE version and approved private API sources. The preview should show a private Flannel cluster with one managed pool and two subnets. Keep the backend URL, credentials profile name, stack name, and stack passphrase for later updates or teardown.

After deployment, verify that OCI lists a nonempty checkpoint named for your stack under the selected prefix.

```sh
oci os object list --namespace-name "$namespace" --bucket-name "$bucket" \
  --region "$bucket_region" --prefix "$prefix/.pulumi/stacks/" \
  --fields name,size --all --output json
```

## Flannel subnet layout

With `network.mode: create`, OKE derives the required `api` and `workers` subnets from the first VCN CIDR. Both are private in this example. The `internal_lb` and `public_lb` blocks enable the optional load balancer subnets and set their listener rules.

| Subnet | Generated CIDR | Visibility |
| --- | --- | --- |
| `api` | `10.50.0.0/24` | Private |
| `workers` | `10.50.1.0/24` | Private |
| `internal_lb` | `10.50.3.0/24` | Private |
| `public_lb` | `10.50.4.0/24` | Public |

To choose the API and worker CIDRs explicitly, uncomment the `network.vcn.subnets` block in [flannel.yaml](flannel.yaml). Keep the subnet CIDRs within the VCN and choose non-overlapping ranges. Flannel carries pod traffic over an overlay, so this layout needs no dedicated OCI pod subnet.

## Use a preemptible managed node pool

Select `../examples/oke/flannel-preemptible.yaml` as `okeInputFile` on a fresh stack. The `system` pool uses on-demand capacity. The `batch` pool requests preemptible `VM.Standard.E4.Flex` capacity and deletes its boot volumes when OCI reclaims its nodes. Select a preemptible-capable shape with an OKE image available in the target region. [OCI preemptible worker nodes](https://docs.oracle.com/en-us/iaas/Content/ContEng/Tasks/contengusingpreemptiblecapacity.htm)

OKE taints preemptible workers. To run an interruption-tolerant workload on the `batch` pool, add the selector and toleration to its Pod spec. [OKE preemptible taint](https://docs.oracle.com/en-us/iaas/Content/ContEng/Tasks/contengusingpreemptiblecapacity.htm)

```yaml
nodeSelector:
  capacity: preemptible
tolerations:
  - key: oci.oraclecloud.com/oke-is-preemptible
    operator: Exists
```

See the [module inputs and outputs](../../docs/oke.md) for configuration details.
