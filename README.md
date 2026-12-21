# Pulumi modules for Oracle Cloud Infrastructure

Deploy OCI networks, virtual machines, and Kubernetes clusters with three reusable Pulumi Python components. Use each module independently or pass Network outputs to Compute and OKE in the same stack.

## Modules

| Module | What it provisions | Documentation |
| --- | --- | --- |
| **Network (VCN)** | IPv4 or dual-stack VCNs, subnets, route tables, security lists, and optional gateways. | [Examples](#network-examples) · [Inputs](docs/network.md#configuration-inputs) · [Outputs](docs/network.md#outputs) |
| **Compute** | On-demand or preemptible VMs on an existing subnet or a new VCN, with optional replicas and data volumes. | [Examples](#compute-examples) · [Inputs](docs/compute.md#configuration-inputs) · [Outputs](docs/compute.md#outputs) |
| **OKE** | Managed Kubernetes with Flannel or VCN-native networking, on-demand or preemptible pools, and optional Enhanced add-ons. | [Examples](#oke-examples) · [Inputs](docs/oke.md#cluster-configuration-inputs) · [Outputs](docs/oke.md#outputs) |

## Run an example

Complete the [deployment prerequisites](pre-requisties.md) and activate the Python environment. The examples use the local package by default. Set `MODULE_SOURCE` before installing to use a pinned Git revision. Each example uses local state by default and has an Object Storage URL in its `Pulumi.yaml`. Choose the backend before initializing a stack. [Package installation](pre-requisties.md#2-install-the-package) · [State backends](pre-requisties.md#4-select-a-pulumi-state-backend)

From the repository root, change to the example folder you want to run. For example:

```sh
cd examples/compute
pulumi stack init dev
pulumi config set oci:region '<oci-region>'
pulumi config set compartmentId '<compartment-ocid>'
```

Use a fresh stack when trying a different topology. Set [OCI provider authentication](pre-requisties.md#5-configure-oci-provider-authentication) as needed, then choose one of the input files below.

### Network examples

Run from `examples/network`.

| Input | Deployment |
| --- | --- |
| [private-vcn.yaml](examples/network/private-vcn.yaml) | Two private subnets with a service gateway. |
| [public-private-vcn.yaml](examples/network/public-private-vcn.yaml) | Public edge and private app subnets with internet and NAT gateways. |

```sh
pulumi config set inputFile private-vcn.yaml
```

### Compute examples

Run from `examples/compute`.

| Input | Deployment |
| --- | --- |
| [vm-with-new-vcn.yaml](examples/compute/vm-with-new-vcn.yaml) | One private Linux VM, a new VCN, and a subnet. |
| [single-private-vm.yaml](examples/compute/single-private-vm.yaml) | One private Linux VM on an existing subnet. |
| [replicas-with-data-volumes.yaml](examples/compute/replicas-with-data-volumes.yaml) | Two VMs on an existing subnet with a data volume per replica. |
| [preemptible-vm.yaml](examples/compute/preemptible-vm.yaml) | A preemptible VM on an existing subnet. Choose a supported shape available in your region. |

```sh
pulumi config set sshPublicKey "$(cat "$HOME/.ssh/id_ed25519.pub")"
pulumi config set inputFile vm-with-new-vcn.yaml
```

For the existing-subnet examples, also run `pulumi config set subnetId '<existing-subnet-ocid>'`. The private VM examples require a reachable network path and permitted ingress for SSH.

### OKE examples

Run from `examples/oke`.

| Input | Deployment |
| --- | --- |
| [flannel.yaml](examples/oke/flannel.yaml) | Private API and worker subnets, plus internal and public load balancer roles. |
| [flannel-preemptible.yaml](examples/oke/flannel-preemptible.yaml) | On-demand system pool and a preemptible batch pool. |
| [vcn-native-existing.json](examples/oke/vcn-native-existing.json) | Existing VCN, Enhanced add-ons, and autoscaling. |
| [vcn-native-dual-stack.yaml](examples/oke/vcn-native-dual-stack.yaml) | VCN-native IPv4/IPv6 networking and a private API. |
| [object-storage.yaml](examples/oke/object-storage.yaml) | Basic private Flannel cluster with one managed pool, suitable for testing a shared state backend. |

```sh
cp flannel.yaml flannel.local.yaml
pulumi config set okeInputFile flannel.local.yaml
```

Edit the copied input for the regional Kubernetes version, available worker shape, and approved API client CIDRs. Keep the Flannel input beside its cloud-init script. See [OKE access, IAM, kubeconfig, and workload Services](docs/deployment.md#deploy-oke-v1).

### Preview and apply

```sh
pulumi preview --diff
pulumi up
pulumi stack output --json
```

Review the preview before applying. Use the same backend and stack for future updates. See [changes and deletion protection](docs/deployment.md#changes-and-deletion-protection) before teardown.

## Additional documentation

- [Use the combined Pulumi project](docs/deployment.md) for Network, Compute, and OKE in one stack.
- [Install into your own Python project](pre-requisties.md#install-into-your-own-project) from Git or a local checkout.
- [OKE acceptance evals](evals/oke/README.md) cover the live validation scenarios and evidence requirements.
