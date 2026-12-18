# Prerequisites for Pulumi OCI deployments

Use this guide to prepare a workstation or runner for the Network, Compute, and OKE modules. The example guides provide the topology-specific stack settings and deployment commands.

## 1. Install the tools

- Install the Pulumi CLI and Python 3.11 or newer. The commands here use Python 3.12 and Bash or Zsh. [Pulumi CLI installation](https://www.pulumi.com/docs/install/) · [Pulumi Python runtime](https://www.pulumi.com/docs/iac/languages-sdks/python/)
- Install the OCI CLI if you plan to generate OKE kubeconfig, verify OCI resources from the terminal, or check an Object Storage checkpoint. The Pulumi provider uses the OCI API directly for deployment. [OCI CLI setup](https://docs.oracle.com/en-us/iaas/Content/API/Concepts/cliconcepts.htm) · [Pulumi OCI provider](https://www.pulumi.com/registry/packages/oci/installation-configuration/)
- Have `kubectl` available to verify OKE worker readiness and an SSH client if you plan to log in to Linux VMs or worker nodes.

From the repository root, create a Python environment and install the modules.

```sh
pulumi version
python3.12 --version
python3.12 -m venv oci-modules/venv
source oci-modules/venv/bin/activate
python -m pip install ./oci-modules
```

Use the active environment for the Network and Compute example projects. The OKE project selects `oci-modules/venv` through its `Pulumi.yaml`. To install the package in a different Pulumi Python project, follow the [Git install instructions](README.md#install-from-git).

## 2. Prepare OCI access and deployment values

Choose a subscribed OCI region and collect the compartment OCID. Confirm that the identity running Pulumi can read the resources the example reuses and create, update, and delete the resources it manages. For deployments across compartments, check the permissions in each affected compartment. [OCI IAM policy examples](https://docs.oracle.com/en-us/iaas/Content/Identity/policiescommon/commonpolicies.htm)

| Module | What to have ready |
| --- | --- |
| [Network](examples/network/README.md) | VCN and subnet CIDRs. Check for overlap with any networks you intend to connect. Gather existing gateway, route table, or security list OCIDs if the configuration references them. |
| [Compute](examples/compute/README.md) | An existing subnet OCID or the CIDRs for a new VCN and subnet. Select an available shape and OS image, and have an SSH public key for Linux VMs. Confirm shape capacity and quota in the intended availability domain. |
| [OKE](examples/oke/README.md) | A supported regional Kubernetes patch version, a compatible worker shape, and approved client CIDRs. For an existing network, collect the VCN and required role subnet OCIDs. For a private API, identify a client with a route to the API subnet. Review the selected topology's IAM requirements. |

For SSH, use the public `.pub` file as the input and keep the matching private key on the client. The Compute examples use `sshPublicKey`. The combined Pulumi project can use `sshPublicKeys` for Linux VMs, managed workers, or an OKE operator VM. Network-only deployments require no SSH key.

## 3. Select a Pulumi backend

Choose a backend before creating or selecting your stack. Keep access to that backend and its secrets provider for future updates and teardown. Pulumi backend credentials and OCI provider credentials serve separate purposes. [Pulumi state and backends](https://www.pulumi.com/docs/iac/concepts/state-and-backends/)

| Backend | How to select it |
| --- | --- |
| Local filesystem | Run `pulumi login --local`. |
| Pulumi Cloud | Run `pulumi login https://api.pulumi.com` and authenticate to the appropriate organization. |
| OCI Object Storage | Use an existing private bucket and an OCI Customer Secret Key. Follow the [Object Storage backend setup](examples/oke/README.md#store-state-in-oci-object-storage). |

Run `pulumi whoami --verbose` to confirm your selected backend before deployment. If your shell sets `PULUMI_BACKEND_URL`, make sure it points to the intended backend.

## 4. Configure OCI provider authentication

From the directory for your chosen example, create or select its stack. Choose one of the following authentication methods before running `pulumi preview`. [Pulumi OCI provider settings](https://www.pulumi.com/registry/packages/oci/api-docs/provider/)

### API signing key

Use an API-key profile in `~/.oci/config` with your user and tenancy OCIDs, fingerprint, region, and the path to the private signing key. Keep the key outside the repository. Replace `DEFAULT` with your profile name when using a named profile. [OCI SDK and CLI configuration file](https://docs.oracle.com/en-us/iaas/Content/API/Concepts/sdkconfig.htm)

```sh
pulumi config set oci:auth ApiKey
pulumi config set oci:configFileProfile DEFAULT
```

### Instance principal

Use this option when Pulumi runs on an OCI Compute instance with an authorized instance principal. Confirm its dynamic group has the required permissions in the target compartments. [OCI instance principals](https://docs.oracle.com/en-us/iaas/Content/Identity/Tasks/callingservicesfrominstances.htm)

```sh
pulumi config set oci:auth InstancePrincipal
```

## 5. Continue with the example

Use the selected guide to set `oci:region`, `compartmentId`, and the topology input file. Run the preview from the directory containing the example's `Pulumi.yaml`, and confirm the intended stack, region, and resource changes before applying.

- [Network](examples/network/README.md) creates a VCN and subnets.
- [Compute](examples/compute/README.md) deploys VMs in an existing subnet or a new VCN.
- [OKE](examples/oke/README.md) deploys a managed Kubernetes cluster and shows how to verify its workers.

If preview returns an authentication error, check the selected provider authentication method and OCI profile. For an authorization or resource lookup error, check the region, compartment or resource OCID, and the identity's permissions. For a shape or Kubernetes version error, check what OCI offers in the selected region and availability domain.
