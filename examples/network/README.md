# Network examples

Each example provisions a Network component in its own Pulumi stack.

| Input file | Creates |
| --- | --- |
| [private-vcn.yaml](private-vcn.yaml) | Two private subnets with service-gateway access to Oracle Services Network. |
| [public-private-vcn.yaml](public-private-vcn.yaml) | A public edge subnet and private app subnet with a shared route table, NAT, and private HTTPS egress. |

From the repository root, activate your Pulumi Python environment and run:

```sh
python -m pip install ./oci-modules
cd examples/network
pulumi stack init network-private
pulumi config set oci:region '<region>'
pulumi config set compartmentId '<compartment-ocid>'
pulumi config set inputFile private-vcn.yaml
pulumi preview --diff
```

For the second example, use a new stack and set `inputFile` to `public-private-vcn.yaml`. See [inputs and outputs](../../docs/network.md) and [deletion protection](../../oci-modules/README.md#changes-and-deletion-protection).
