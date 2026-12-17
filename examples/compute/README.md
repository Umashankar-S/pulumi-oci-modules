# Compute examples

Both examples provision instances on an existing subnet. Supply a subnet reachable through your approved administration path and an OCI region that offers the selected instance shape.

| Input file | Creates |
| --- | --- |
| [single-private-vm.yaml](single-private-vm.yaml) | One private Oracle Linux VM. |
| [replicas-with-data-volumes.yaml](replicas-with-data-volumes.yaml) | Two private Oracle Linux VMs with a 50 GB data volume attached to each. |

From the repository root, activate your Pulumi Python environment and run:

```sh
python -m pip install ./oci-modules
cd examples/compute
pulumi stack init compute-single
pulumi config set oci:region '<region>'
pulumi config set compartmentId '<compartment-ocid>'
pulumi config set subnetId '<existing-subnet-ocid>'
pulumi config set sshPublicKey "$(cat ~/.ssh/id_ed25519.pub)"
pulumi config set inputFile single-private-vm.yaml
pulumi preview --diff
```

For the second example, use a new stack and set `inputFile` to `replicas-with-data-volumes.yaml`. Format and mount the attached data volumes in the guest as needed. See [inputs and outputs](../../docs/compute.md) and [deletion protection](../../oci-modules/README.md#changes-and-deletion-protection).
