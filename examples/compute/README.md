# Compute examples

Deploy into an existing subnet or create the VCN and its subnet in the same stack. Select an OCI region that offers the chosen instance shape.

See the [Compute module reference](../../docs/compute.md) for supported topologies and all inputs and outputs.

## Examples

| Input file | Creates |
| --- | --- |
| [single-private-vm.yaml](single-private-vm.yaml) | One private Oracle Linux VM in an existing subnet. |
| [replicas-with-data-volumes.yaml](replicas-with-data-volumes.yaml) | Two private Oracle Linux VMs in an existing subnet with a 50 GB data volume attached to each. |
| [vm-with-new-vcn.yaml](vm-with-new-vcn.yaml) | A VCN, a private subnet, and one Oracle Linux VM attached to the new subnet. |
| [preemptible-vm.yaml](preemptible-vm.yaml) | One preemptible Oracle Linux VM in an existing subnet, with your SSH public key. |

## Use an existing subnet

Supply a subnet reachable through your approved administration path.

Use the [shared prerequisites](../../pre-requisties.md) to install the package and select a backend. After initializing an example stack, [configure OCI authentication](../../pre-requisties.md#4-configure-oci-provider-authentication) before previewing. Run from the repository root with the Python environment active.

```sh
cd examples/compute
pulumi stack init compute-single
pulumi config set oci:region '<region>'
pulumi config set compartmentId '<compartment-ocid>'
pulumi config set subnetId '<existing-subnet-ocid>'
pulumi config set sshPublicKey "$(cat ~/.ssh/id_ed25519.pub)"
pulumi config set inputFile single-private-vm.yaml
pulumi preview --diff
```

For the replica example, use a new stack and set `inputFile` to `replicas-with-data-volumes.yaml`. Format and mount the attached data volumes in the guest as needed.

## Create the network and VM together

From `examples/compute`, use a fresh stack:

```sh
pulumi stack init compute-new-vcn
pulumi config set oci:region '<region>'
pulumi config set compartmentId '<compartment-ocid>'
pulumi config set sshPublicKey "$(cat ~/.ssh/id_ed25519.pub)"
pulumi config set inputFile vm-with-new-vcn.yaml
pulumi preview --diff
```

The VM uses the new `app` subnet through its `subnet_key`. The stack exports `vcn_id`, `subnet_ids`, and `instances`. The sample uses a private IP and an Oracle Services Network gateway. For SSH access, connect the VCN to an approved management network and add an ingress rule for that source.

## Launch a preemptible VM with your SSH public key

From `examples/compute`, use a fresh stack:

```sh
pulumi stack init compute-preemptible
pulumi config set oci:region '<region>'
pulumi config set compartmentId '<compartment-ocid>'
pulumi config set subnetId '<existing-subnet-ocid>'
pulumi config set sshPublicKey "$(cat "$HOME/.ssh/id_ed25519.pub")"
pulumi config set inputFile preemptible-vm.yaml
pulumi preview --diff
```

The example selects `VM.Standard.E4.Flex`. To use another supported shape, edit `vms.batch.shape` and adjust `ocpus` and `memory_in_gbs` for that shape. Oracle lists `VM.Standard.E5.Flex` and `VM.Standard3.Flex` as alternatives. Capacity depends on the region and availability domain. This VM has a private IP, so SSH requires a reachable private path. OCI can terminate the instance when it reclaims capacity. The example deletes its boot volume on reclamation. [OCI preemptible instances](https://docs.oracle.com/en-us/iaas/Content/Compute/Concepts/preemptible.htm)

See [inputs and outputs](../../docs/compute.md) and [deletion protection](../../oci-modules/README.md#changes-and-deletion-protection).
