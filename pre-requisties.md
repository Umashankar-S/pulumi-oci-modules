# Prerequisites for Pulumi OCI deployments

Use this guide with the [Network, Compute, and OKE examples](README.md#run-an-example). Package source and state backend are independent choices.

## 1. Install the tools

Install the Pulumi CLI, Git, and Python 3.11 or later. These commands use Python 3.12 and Bash or Zsh. Use the OCI CLI for kubeconfig and OCI resource checks. Have `kubectl` for OKE readiness checks and an SSH client if you plan to connect to Linux instances. [Pulumi CLI installation](https://www.pulumi.com/docs/install/) · [OCI CLI setup](https://docs.oracle.com/en-us/iaas/Content/API/Concepts/cliconcepts.htm)

## 2. Install the package

From the repository root, create and activate a shared virtual environment. Leave `MODULE_SOURCE` unset to install from the checkout's `oci-modules` directory.

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --force-reinstall "${MODULE_SOURCE:-$PWD/oci-modules}"
```

To use the Git package, set `MODULE_SOURCE` before running the install command above. A release tag or full commit SHA pins the version. For a private repository, configure Git authentication through a credential helper or SSH.

```sh
export MODULE_SOURCE='git+https://github.com/Umashankar-S/pulumi-oci-modules.git@f3e64b9ea7d95df18ecfe08e0f27b1de848f6ad2#subdirectory=oci-modules'
```

`MODULE_SOURCE` also accepts an absolute local path to a directory containing `pyproject.toml`. Keep the environment active when running any of the three examples. To return to the checkout package, run `unset MODULE_SOURCE` and repeat the install command. [pip Git dependencies](https://pip.pypa.io/en/stable/topics/vcs-support/#git) · [Local project installs](https://pip.pypa.io/en/stable/topics/local-project-installs/)

### Install into your own project

For an existing Pulumi Python project, add the following to its `requirements.txt`, then run `python -m pip install -r requirements.txt` in that project's environment.

```text
pulumi-oci-modules @ git+https://github.com/YOUR-ORG/YOUR-REPO.git@YOUR-REVISION#subdirectory=oci-modules
```

A local dependency can use `pulumi-oci-modules @ file:///absolute/path/to/repo/oci-modules`.

## 3. Prepare OCI access

Choose a subscribed OCI region and collect the compartment OCID. Confirm the deployment identity can read any resources the example reuses and manage the resources the stack creates. Check each affected compartment for cross-compartment deployments. [OCI IAM policy examples](https://docs.oracle.com/en-us/iaas/Content/Identity/policiescommon/commonpolicies.htm)

| Module | What to have ready |
| --- | --- |
| [Network](README.md#network-examples) | VCN and subnet CIDRs. Check for overlap with networks you plan to connect. Gather any gateway, route table, or security list OCIDs the input references. |
| [Compute](README.md#compute-examples) | An existing subnet OCID or new VCN and subnet CIDRs, an available VM shape and image, and a Linux SSH public key. |
| [OKE](README.md#oke-examples) | A supported regional Kubernetes patch and worker shape, approved client CIDRs, and a reachable private API path if using private access. Gather VCN and role subnet OCIDs for existing-network configurations. |

Pass only the public `.pub` key to the Compute example. OKE can use `sshPublicKeys` when worker or operator SSH access is needed.

## 4. Select a Pulumi state backend

Choose the backend before initializing a stack and use the same backend for subsequent operations. Each example's `Pulumi.yaml` has both URL forms. The backend is set there because Pulumi reads it before loading the infrastructure input. [Pulumi state and backends](https://www.pulumi.com/docs/iac/concepts/state-and-backends/)

### Local state

From the chosen example directory, keep `backend.url: file://./.state` and create the local backend directory.

```sh
unset PULUMI_BACKEND_URL
mkdir -p .state
pulumi whoami --verbose
```

### OCI Object Storage

Use an existing private bucket. Configure a local AWS credentials profile using an OCI Customer Secret Key with permission to use the bucket prefix for Pulumi state and locks. In the example's `Pulumi.yaml`, comment the local URL, uncomment the S3 URL, and replace the bucket, unique prefix, bucket region, and namespace placeholders. The bucket region can differ from the deployment region. [OCI S3-compatible access](https://docs.oracle.com/en-us/iaas/Content/Object/Tasks/s3compatibleapi.htm) · [Pulumi self-managed backend permissions](https://www.pulumi.com/docs/iac/operations/stack-management/using-a-diy-backend/#required-permissions)

```sh
unset PULUMI_BACKEND_URL AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN
export AWS_PROFILE='<oci-s3-credentials-profile>'
pulumi whoami --verbose
```

Verify the URL before initializing the stack. Keep the stack passphrase and access to the state for later updates. In CI, `PULUMI_BACKEND_URL` can override the project URL.

## 5. Configure OCI provider authentication

Initialize or select the stack from the chosen example directory first. Select one of these provider authentication methods before previewing. The provider identity is independent of the Object Storage backend credentials. [Pulumi OCI provider settings](https://www.pulumi.com/registry/packages/oci/api-docs/provider/)

### API signing key

Use an API-key profile in `~/.oci/config`. Keep the private signing key outside the repository. Replace `DEFAULT` if you use a named profile. [OCI SDK and CLI configuration](https://docs.oracle.com/en-us/iaas/Content/API/Concepts/sdkconfig.htm)

```sh
pulumi config set oci:auth ApiKey
pulumi config set oci:configFileProfile DEFAULT
```

### Instance principal

If Pulumi runs on an authorized OCI Compute instance, use its instance principal. Confirm its dynamic group has permissions in the target compartments. [OCI instance principals](https://docs.oracle.com/en-us/iaas/Content/Identity/Tasks/callingservicesfrominstances.htm)

```sh
pulumi config set oci:auth InstancePrincipal
```

Return to the [example commands](README.md#run-an-example) to set the region, compartment, and input file, then run the preview.
