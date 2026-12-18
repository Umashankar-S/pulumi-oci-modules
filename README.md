# Pulumi modules for Oracle Cloud Infrastructure

Deploy OCI networks, virtual machines, and Kubernetes clusters with three reusable Pulumi Python components. Use a component on its own, or pass network outputs to Compute and OKE to deploy them together.

## Get started

1. Follow the [deployment prerequisites](pre-requisties.md) to install the tools, configure OCI authentication, and choose a Pulumi state backend.
2. Choose a module and its example below. The example guide shows the inputs to set and the commands to preview and deploy.
3. To use the components in your own Pulumi program, [install the package from Git](#install-from-git) and use the module's input and output reference.

## Modules

| Module | What it provisions | Documentation |
| --- | --- | --- |
| **Network (VCN)** | Creates a VCN with public or private subnets, route tables, security lists, and optional gateways. Supports IPv4 and dual-stack networks. | [Examples](examples/network/README.md) · [Topology and gateways](docs/network.md#topology) · [Inputs](docs/network.md#configuration-inputs) · [Outputs](docs/network.md#outputs) |
| **Compute** | Launches VM groups in an existing subnet or a new VCN. Supports on-demand and preemptible capacity, replicas, and attached data volumes. | [Examples](examples/compute/README.md) · [Instance modes](docs/compute.md#instance-modes) · [Inputs](docs/compute.md#configuration-inputs) · [Outputs](docs/compute.md#outputs) |
| **OKE** | Creates managed Kubernetes clusters and worker pools on a new or existing VCN. Supports Flannel, VCN-native networking, preemptible and autoscaled pools, and OCI-managed add-ons on Enhanced clusters. | [Examples](examples/oke/README.md) · [Topology, workers, and add-ons](docs/oke.md#topology) · [Inputs](docs/oke.md#cluster-configuration-inputs) · [Outputs](docs/oke.md#outputs) |

## Deployment guides

| Task | Guide |
| --- | --- |
| Set up OCI credentials, CLI tools, Python, and Pulumi state | [Deployment prerequisites](pre-requisties.md) |
| Run the combined Pulumi project | [Configuration and deployment](oci-modules/README.md) |
| Store OKE stack state in an existing OCI Object Storage bucket | [Object Storage backend](examples/oke/README.md#store-state-in-oci-object-storage) |
| Configure private OKE access, IAM, and workload exposure | [OKE deployment guide](oci-modules/README.md#deploy-oke-v1) |
| Manage updates and intentional teardown | [Changes and deletion protection](oci-modules/README.md#changes-and-deletion-protection) |

## Install from Git

Add this line to your Pulumi Python project's `requirements.txt`. Replace the repository URL and revision with your hosted repository and a release tag or full commit SHA.

```text
pulumi-oci-modules @ git+https://github.com/YOUR-ORG/YOUR-REPO.git@YOUR-REVISION#subdirectory=oci-modules
```

Run `python -m pip install -r requirements.txt` in the environment used by your Pulumi project. Private repositories can use a Git SSH URL with your existing Git authentication. From a checkout, install the same package from the repository root with `python -m pip install ./oci-modules`. [pip Git dependencies](https://pip.pypa.io/en/stable/topics/vcs-support/#git)

## Development and validation

- From the repository root, install with `python -m pip install -e ./oci-modules` and run `python -m unittest discover -s evals/modules -v` for offline module tests.
- The [OKE acceptance evals](evals/oke/README.md) describe seven live validation scenarios, including the expected inputs and [evidence requirements](evals/oke/requirements.md).

The documentation layout draws on Oracle's [Terraform VCN module](https://github.com/oracle-terraform-modules/terraform-oci-vcn) and [Terraform OKE module](https://github.com/oracle-terraform-modules/terraform-oci-oke).
