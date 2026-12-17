# Pulumi modules for Oracle Cloud Infrastructure

Use three Python components to deploy an OCI virtual cloud network, Compute instances, or an Oracle Kubernetes Engine cluster. Combine components in one Pulumi program or run them in separate stacks.

| Module | Python import | Reference | Examples |
| --- | --- | --- | --- |
| Network | `oci_modules.network.Vcn` | [Inputs and outputs](docs/network.md) | [Private VCN and public/private VCN](examples/network/) |
| Compute | `oci_modules.compute.VmGroup` | [Inputs and outputs](docs/compute.md) | [Private VM and replicated data volumes](examples/compute/) |
| OKE | `oci_modules.oke.Oke` | [Inputs and outputs](docs/oke.md) | [Flannel, existing VCN, and dual stack](examples/oke/) |

## Install from Git

Use Python 3.11 or later and the Pulumi CLI. Add the following line to your Pulumi Python project's `requirements.txt`. Replace the URL and revision with your hosted repository and a release tag or full commit SHA.

```text
pulumi-oci-modules @ git+https://github.com/YOUR-ORG/YOUR-REPO.git@YOUR-REVISION#subdirectory=oci-modules
```

Run `python -m pip install -r requirements.txt` in the environment used by your Pulumi project. The three components share one Python distribution and the OCI provider version. Private repositories can use a Git SSH URL and your existing Git authentication. See [pip Git dependencies](https://pip.pypa.io/en/stable/topics/vcs-support/#git).

From this repository's root, install the same distribution with `python -m pip install ./oci-modules`. The [configuration and deployment guide](oci-modules/README.md) covers OCI authentication, stack inputs, and optional OCI Object Storage state.

```python
from oci_modules.network import Vcn, VcnConfig

network = Vcn(
    "app-network",
    VcnConfig(subnets={"app": {"cidr": "10.50.1.0/24"}}),
    compartment_id=compartment_id,
)
```

Pass `network.subnets` to Compute as `subnet_refs`, or build an `ExistingOkeNetwork` from the VCN and subnet IDs. Keep component names and logical keys stable for deployed stacks.

## Validate

- Run the local component tests from `oci-modules` with `python -m unittest -v` after installing the package dependencies.
- See the [seven OKE acceptance evals](evals/oke/) for deployment templates, expected inputs, evidence requirements, and OCI verification commands.
- The [standalone VM walkthrough](pre-requisties.md) describes the original OCI setup and SSH workflow.

The repository follows the module reference and examples layout of [Oracle's Terraform OKE module](https://github.com/oracle-terraform-modules/terraform-oci-oke).
