# Deploy your first OCI VM with Pulumi and Python

This walkthrough uses this repository's [`network.py`](network.py) and [`vm.py`](vm.py) to deploy one Oracle Linux VM and its network in a dedicated `dev` stack. The group of resources includes a VCN, a public subnet, an internet gateway, a route table, and a security list. The commands use Bash or Zsh on macOS or Linux.

## 1. Install the tools

Install Python 3.12 and the Pulumi CLI. If you use Homebrew on macOS, install the CLI with `brew install pulumi`. For other installation methods, see the [Pulumi CLI installation guide](https://www.pulumi.com/docs/install/).

```bash
pulumi version
python3.12 --version
ssh -V
```

On hosts with both an older system `python3` and Python 3.12, use `python3.12` to create the lab's virtual environment. If `python3 --version` already shows 3.12 and the versioned command is unavailable, use `python3` in its place. Have OpenSSH available for generating an SSH key and connecting to the VM. Pulumi's OCI provider handles API calls directly, so the OCI CLI is optional. [Pulumi Python documentation](https://www.pulumi.com/docs/iac/languages-sdks/python/) · [OCI provider setup](https://www.pulumi.com/registry/packages/oci/installation-configuration/)

## 2. Gather your OCI values and keys

1. Choose an OCI region that your tenancy is subscribed to and a sandbox compartment. Copy the compartment OCID from **Identity & Security → Compartments**.
2. Confirm that the identity running Pulumi can create and delete Compute instances, their boot volumes, and VCN resources in that compartment, and can list availability domains and images. If you use an OCI bastion with instance principal authentication, the policies apply to the bastion's dynamic group. [OCI IAM policy examples](https://docs.oracle.com/en-us/iaas/Content/Identity/policiescommon/commonpolicies.htm) · [OCI instance principals](https://docs.oracle.com/en-us/iaas/Content/Identity/Tasks/callingservicesfrominstances.htm)
3. If you plan to use the `[DEFAULT]` profile and need to set it up, open your user profile in the OCI Console and go to **API Keys → Add API Key**. Generate a key pair and download the private PEM, or upload the public half of an existing OCI API signing key. Use **Configuration File Preview** to populate `[DEFAULT]` in `~/.oci/config`. Set `key_file` to the absolute path of the private PEM. Keep the PEM outside the project and restrict its permissions with `chmod 600`. [OCI API signing keys](https://docs.oracle.com/en-us/iaas/Content/Identity/Tasks/managingcredentials.htm)
4. Use a separate SSH key pair to log in to the VM. To create one, run the commands below. If you already have a suitable key, keep it and substitute its paths in the stack configuration and SSH command.

```bash
mkdir -p "$HOME/.ssh"
ssh-keygen -t ed25519 -f "$HOME/.ssh/oci-pulumi-vm"
```

Find the public IPv4 address of the connection you'll SSH from and use its `/32` CIDR. If you connect over a VPN, use the public egress IP of that connection. This value controls inbound TCP port 22 on the lab subnet.

## 3. Scaffold the Pulumi project

Start from the folder containing this guide, `network.py`, and `vm.py`. Use a new directory for the lab so `pulumi new` can write its starter files there.

```bash
source_dir="$PWD"
mkdir "$HOME/pulumi-oci-vm-lab"
cd "$HOME/pulumi-oci-vm-lab"
pulumi new python --name oci-vm-lab --generate-only
cp "$source_dir/network.py" "$source_dir/vm.py" .
```

Use `pip` if the template prompts for a Python toolchain. Verify or set the following in the generated `Pulumi.yaml`, preserving any description and template options. [Pulumi new](https://www.pulumi.com/docs/iac/cli/commands/pulumi_new/) · [Python dependency management](https://www.pulumi.com/docs/iac/languages-sdks/python/#managing-python-dependencies)

```yaml
name: oci-vm-lab
runtime:
  name: python
  options:
    toolchain: pip
    virtualenv: venv
```

For a fresh setup, create `venv` with Python 3.12 explicitly.

```bash
python3.12 -m venv venv
./venv/bin/python --version
./venv/bin/python3 --version
source venv/bin/activate
```

### Fix an existing environment that still uses Python 3.6

If `venv` already exists, check both executables using the paths above. If either is missing or reports an older version, run the recovery commands below from the lab directory. Running `python3.12 -m venv venv` over an existing directory can preserve old `python` and `python3` symlinks. [Python virtual environments](https://docs.python.org/3.12/library/venv.html#venv.EnvBuilder.setup_python)

```bash
if [[ -n "${VIRTUAL_ENV:-}" ]]; then
    deactivate
fi
mv venv "venv-old-$(date +%Y%m%d-%H%M%S)" &&
    python3.12 -m venv venv &&
    ./venv/bin/python --version &&
    ./venv/bin/python3 --version &&
    source venv/bin/activate
```

If both direct checks show 3.12 but bare `python` still reports 3.6 after activation, run `type -a python python3` to check for a shell alias or function. The direct checks show the version Pulumi can use from `venv`.

### Install the Pulumi dependencies

Keep the template's `pulumi` dependency in `requirements.txt` and add `pulumi-oci` on its own line if it is missing. Install dependencies after both direct checks show 3.12. `virtualenv: venv` tells Pulumi to use the project's environment for future runs. [Pulumi virtual environments](https://www.pulumi.com/docs/iac/languages-sdks/python/#managing-python-dependencies)

```bash
pulumi install
```

Log in to the local Pulumi state backend and create the stack. Keep access to that state and any stack passphrase so you can update or destroy the deployment later. If you use Pulumi Cloud instead, run `pulumi login` before `pulumi stack init dev`. [Pulumi state and backends](https://www.pulumi.com/docs/iac/concepts/state-and-backends/)

```bash
pulumi login --local
pulumi stack init dev
```

## 4. Configure the stack

Choose one of the two authentication options below, then apply the shared VM settings. Run the commands from the lab directory.

### Option 1. Instance principal on an OCI bastion

If `OCI_CLI_AUTH=instance_principal` is set on your bastion, configure Pulumi separately to use the same instance principal. Set `oci:region` to the target deployment region. Instance principal authentication skips the API signing key and user credentials. [Pulumi OCI provider settings](https://www.pulumi.com/registry/packages/oci/api-docs/provider/) · [OCI instance principal authentication](https://docs.oracle.com/en-us/iaas/Content/dev/terraform/configuring.htm#instance-principal-authorization)

```bash
pulumi config set oci:auth InstancePrincipal
pulumi config set oci:region us-ashburn-1
```

### Option 2. OCI CLI `[DEFAULT]` profile with an API signing key

Use this option when `~/.oci/config` contains a working `[DEFAULT]` profile for **API-key authentication**. Pulumi reads `tenancy`, `user`, `fingerprint`, `key_file`, and `region` from that profile. Set `oci:region` only when the stack needs a different deployment region. If you previously configured credentials directly on the stack, remove those overrides so Pulumi can use the profile values. [OCI provider configuration keys](https://www.pulumi.com/registry/packages/oci/installation-configuration/) · [Oracle OCI profile configuration](https://docs.oracle.com/en-us/iaas/Content/dev/terraform/configuring.htm#using-the-sdk-and-cli-configuration-file)

```bash
pulumi config set oci:auth ApiKey
pulumi config set oci:configFileProfile DEFAULT
```

### VM settings for either authentication method

Replace the example compartment OCID and SSH CIDR with your values. Use the **public** half of your SSH key pair.

```bash
pulumi config set compartmentId 'ocid1.compartment.oc1..REPLACE_ME'
pulumi config set sshPublicKey "$(cat "$HOME/.ssh/oci-pulumi-vm.pub")"
pulumi config set sshAllowedCidr '203.0.113.4/32'  # Replace with your public IP /32
```

## 5. Reuse the VM and network components

Replace the generated `__main__.py` in the lab directory with the code below. The repository's original entry point wires in Object Storage and has the VM disabled. This entry point calls only `Network` and `Vm` and limits inbound SSH to the configured CIDR.

```python
import pulumi
import pulumi_oci as oci

from network import Network, NetworkArgs
from vm import Vm, VmArgs

config = pulumi.Config()
compartment_id = config.require("compartmentId")
ssh_public_key = config.require("sshPublicKey")
ssh_allowed_cidr = config.require("sshAllowedCidr")

availability_domain = config.get("availabilityDomain")
if availability_domain is None:
    domains = oci.identity.get_availability_domains(compartment_id=compartment_id)
    availability_domain = domains.availability_domains[0].name

network = Network(
    "core",
    NetworkArgs(compartment_id=compartment_id, allowed_ssh_cidr=ssh_allowed_cidr),
)

vm = Vm(
    "app-vm",
    VmArgs(
        compartment_id=compartment_id,
        availability_domain=availability_domain,
        subnet_id=network.subnet_id,
        ssh_public_key=ssh_public_key,
        defined_tags=config.get_object("vmDefinedTags"),
    ),
)

pulumi.export("vm_public_ip", vm.public_ip)
```

`VmArgs` defaults to `VM.Standard.E4.Flex` with 1 OCPU, 8 GB of memory, and a compatible Oracle Linux 8 image. Check the shape and image in the OCI Console's **Create instance** form for the region and availability domain you intend to use. To pick a different availability domain, run `pulumi config set availabilityDomain '<full AD name>'`. To use a different compatible Flex shape or Oracle Linux image version, set `shape`, `ocpus`, `memory_in_gbs`, and `operating_system_version` in the `VmArgs` call as needed. Compute and boot storage can incur charges. [OCI instance creation](https://docs.oracle.com/en-us/iaas/Content/Compute/Tasks/launchinginstance.htm)

## 6. Preview, deploy, and connect

```bash
pulumi preview
```

Check that the preview shows an `oci:Core:Instance` and the network resources from step 5. If it shows only `pulumi:pulumi:Stack`, check the lab's `__main__.py`. This usually means Pulumi ran the generated starter program. Replace that file with the code from step 5, confirm `network.py` and `vm.py` are alongside `Pulumi.yaml`, and rerun `pulumi preview` from the lab directory. If `Pulumi.yaml` has a `main` setting, verify that it points to the intended entry point. Once the preview matches, apply it and confirm the prompt.

```bash
pulumi up
pulumi stack output vm_public_ip
ssh -i "$HOME/.ssh/oci-pulumi-vm" "opc@$(pulumi stack output vm_public_ip)"
```

Wait for the VM to finish booting if SSH does not respond immediately. The default user for the OCI Oracle Linux image is `opc`. [Connect to a Linux instance](https://docs.oracle.com/en-us/iaas/Content/Compute/Tasks/connect-to-linux-instance.htm)

| If you see | Check |
| --- | --- |
| `401 NotAuthenticated` | Check `oci:auth` against the option you chose. For instance principal, run Pulumi on the OCI bastion. For `[DEFAULT]`, verify that `key_file` points to the private PEM that matches the registered fingerprint, and check the user, tenancy, and system clock. |
| `404 NotAuthorizedOrNotFound` | Verify the compartment OCID, region, and IAM policies for the bastion's dynamic group or the API-key user. If the VCN and subnet were created and `LaunchInstance` failed, check Compute launch permissions first. |
| `IndexError` during the image lookup, or a capacity or limit error | Check whether the VM shape and image are offered in the selected region and whether the chosen availability domain has capacity and quota. Update the availability domain or `VmArgs` as needed. |
| SSH times out | Verify the instance is running, has a public IP, and `sshAllowedCidr` matches your current public egress IP. If you change that value, apply it with `pulumi up`. |
| SSH reports `Permission denied (publickey)` | Confirm you are using `opc` and the private key paired with the `sshPublicKey` you configured. |

If `LaunchInstance` returns `404` after the network was created, ask the OCI IAM administrator to check `INSTANCE_CREATE`, image read access, VNIC creation and attachment, subnet attachment, and boot-volume access in the target compartment. For instance principal authentication, these permissions apply to the **bastion's dynamic group**. If policies already cover the request, provide the `opc-request-id` from the error so the administrator can investigate the specific launch. [OCI Core permissions by operation](https://docs.oracle.com/en-us/iaas/Content/Identity/Reference/corepolicyreference.htm) · [OCI dynamic group policy examples](https://docs.oracle.com/en-us/iaas/Content/Identity/Tasks/callingservicesfrominstances.htm)

After the permission issue is resolved, run `pulumi preview` in the same stack and check that it plans to create the instance using the existing network. Then retry `pulumi up`. Pulumi records the network resources created before the failure. [Failed updates and state](https://www.pulumi.com/docs/iac/guides/basics/how-pulumi-works/#when-an-update-fails)

## 7. Clean up the lab

From the lab directory with the `dev` stack selected, review and confirm the deletion of the VM and its network.

```bash
pulumi destroy
pulumi stack ls
```

Check that the stack shows zero resources before deleting or moving the lab directory. [Pulumi destroy](https://www.pulumi.com/docs/iac/cli/commands/pulumi_destroy/)
