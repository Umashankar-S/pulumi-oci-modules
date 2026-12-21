# Prerequisites for Pulumi OCI deployments

Use this guide with the [Network, Compute, and OKE examples](README.md#run-an-example). Package source and state backend are independent choices.

## 1. Install the tools

Install the Pulumi CLI, Git, and Python 3.11 or later. These commands use Python 3.12 and Bash or Zsh. Use the OCI CLI for kubeconfig and OCI resource checks. Have `kubectl` for OKE readiness checks and an SSH client if you plan to connect to Linux instances. [Pulumi CLI installation](https://www.pulumi.com/docs/install/) · [OCI CLI setup](https://docs.oracle.com/en-us/iaas/Content/API/Concepts/cliconcepts.htm)

## 2. Prepare the example project and install the package

Choose one starting point. Both paths end in a directory containing `Pulumi.yaml`, `__main__.py`, and the input files, with a Python environment ready to run that project.

### Use a repository checkout

Run from the checkout root. To install from that checkout, leave `MODULE_SOURCE` unset. To use a Git pin or the absolute path to another checkout, set `MODULE_SOURCE` before running the block below. Use the [Git URL format](#start-in-a-new-directory) shown in the next section for a remote package.

```sh
module=network  # Set to network, compute, or oke.
[ -x .venv/bin/python ] || python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --force-reinstall "${MODULE_SOURCE:-$PWD/oci-modules}"
cd "examples/$module"
```

To switch back to the checkout package, run `unset MODULE_SOURCE` and repeat the block from the checkout root. [pip Git dependencies](https://pip.pypa.io/en/stable/topics/vcs-support/#git) · [Local project installs](https://pip.pypa.io/en/stable/topics/local-project-installs/)

### Start in a new directory

Run from the new directory where you want to initialize the stack. This first block fetches the project and input files, which pip does not install. Set `module` to `network`, `compute`, or `oke`. Use the same revision for the files and the package. For a private repository, authenticate to Git before fetching.

```sh
repo='https://github.com/Umashankar-S/pulumi-oci-modules.git'
revision='f9cc1f53342eaed9a21ed4d91947fb577095d1c3'
module=network
example_source="$(mktemp -d)"

(
  set -o pipefail
  git -C "$example_source" init -q &&
  git -C "$example_source" fetch -q --depth 1 "$repo" "$revision" &&
  git -C "$example_source" archive FETCH_HEAD "examples/$module" |
    tar -xkf - --strip-components=2 -C "$PWD"
)
ls Pulumi.yaml __main__.py
```

Verify that `Pulumi.yaml` and `__main__.py` now exist in the current directory. Then install the matching package, reusing your virtual environment if you already created one. [Git archive](https://git-scm.com/docs/git-archive)

```sh
[ -x .venv/bin/python ] || python3.12 -m venv .venv
source .venv/bin/activate
export MODULE_SOURCE="git+${repo}@${revision}#subdirectory=oci-modules"
python -m pip install --force-reinstall "$MODULE_SOURCE"
```

Stay in this directory for the remaining steps.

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

From the directory containing the example's `Pulumi.yaml`, keep `backend.url: file://./.state` and create the local backend directory. Expect `pulumi whoami --verbose` to report `file://./.state`.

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

From the directory containing `Pulumi.yaml`, initialize a stack on the backend you selected in step 4. Replace `dev` with your stack name.

```sh
pulumi stack init dev
```

For an existing stack, use `pulumi stack select <stack-name>` instead. Once the stack is selected, choose one OCI provider authentication method below. The provider identity is independent of the Object Storage backend credentials. [Pulumi OCI provider settings](https://www.pulumi.com/registry/packages/oci/api-docs/provider/)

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

Then configure the deployment region and compartment on the selected stack:

```sh
pulumi config set oci:region '<oci-region>'
pulumi config set compartmentId '<compartment-ocid>'
```

Return to the [example commands](README.md#run-an-example) to choose the input file, set module-specific values, and run the preview.
