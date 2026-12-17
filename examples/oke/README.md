# OKE examples

Use the [OKE Pulumi project](../../oci-modules/Pulumi.yaml) and set its `okeInputFile` to one of these configurations.

| Input file | Topology |
| --- | --- |
| [flannel.yaml](../../oci-modules/oke/examples/flannel.yaml) | New IPv4 VCN, private API, Flannel managed pool, and optional workload listener configuration. |
| [vcn-native-existing.json](../../oci-modules/oke/examples/vcn-native-existing.json) | Existing VCN and subnet OCIDs, VCN-native IPv4, Enhanced add-ons, and autoscaling. |
| [vcn-native-dual-stack.yaml](../../oci-modules/oke/examples/vcn-native-dual-stack.yaml) | New IPv4/IPv6 VCN, VCN-native networking, and a private API. |

See [deployment and kubeconfig instructions](../../oci-modules/README.md#deploy-oke-v1), [inputs and outputs](../../docs/oke.md), and the [acceptance scenarios](../../evals/oke/).
