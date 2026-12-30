# Pulumi modules for Oracle Cloud Infrastructure

Deploy OCI networks, virtual machines, Kubernetes clusters, and managed PostgreSQL database systems with reusable Pulumi Python components. Use each module independently or compose it with Network outputs in the same stack.

## Modules

| Module | What it provisions | Documentation |
| --- | --- | --- |
| **Network (VCN)** | IPv4 or dual-stack VCNs, subnets, route tables, security lists, and optional gateways. | [Examples](#network-examples) · [Defaults](docs/network.md#what-gets-created) · [Inputs](docs/network.md#configuration-inputs) · [Outputs](docs/network.md#outputs) |
| **Compute** | On-demand or preemptible VMs on an existing subnet or a new VCN, with optional replicas and data volumes. | [Examples](#compute-examples) · [Defaults](docs/compute.md#what-gets-created) · [Inputs](docs/compute.md#configuration-inputs) · [Outputs](docs/compute.md#outputs) |
| **OKE** | Managed Kubernetes with Flannel or VCN-native networking, on-demand or preemptible pools, and optional Enhanced add-ons. | [Examples](#oke-examples) · [Defaults](docs/oke.md#what-gets-created) · [Inputs](docs/oke.md#cluster-configuration-inputs) · [Outputs](docs/oke.md#outputs) |
| **PostgreSQL** | Private managed PostgreSQL with optional backup scheduling, custom database settings, and native read-replica autoscaling. | [Examples](#postgresql-examples) · [Defaults](docs/postgres.md#what-gets-created) · [Inputs](docs/postgres.md#configuration-inputs) · [Outputs](docs/postgres.md#outputs) |

## Run an example

Follow the [deployment prerequisites](pre-requisites.md) in order to prepare the example project, install the package, choose a backend, initialize the stack, and configure OCI access. If you have no checkout, use the [new-directory setup](pre-requisites.md#start-in-a-new-directory) in step 2.

For remote state, follow the [OCI Object Storage credentials and backend setup](pre-requisites.md#oci-object-storage) before initializing the stack.

Stay in the directory containing `Pulumi.yaml` with the stack selected. Choose an input below and set any module-specific configuration. Use a fresh stack when trying a different topology.

### Full-stack example

Run from [examples/full-stack](examples/full-stack/). One `pulumi up` creates a shared VCN, a private Linux VM, an Enhanced Flannel OKE cluster with one managed worker pool, and a private OCI Database with PostgreSQL system. OKE uses the `api` and `workers` subnets. The VM uses `app`, and PostgreSQL uses `database` in the same VCN.

| Input | What to configure |
| --- | --- |
| [network.yaml](examples/full-stack/network.yaml) | VCN and four private subnet CIDRs. The app subnet allows TCP 6443 to the private API and TCP 5432 to the database subnet. |
| [compute.yaml](examples/full-stack/compute.yaml) | VM shape, sizing, and the subnet key defined in `network.yaml`. |
| [flannel.yaml](examples/full-stack/flannel.yaml) | A supported regional Kubernetes patch, worker shape, and the app subnet CIDR in the API allowlist. |
| [postgres.yaml](examples/full-stack/postgres.yaml) | PostgreSQL version, DB shape, private subnet key, daily backups, and an NSG allowing TCP 5432 from the app subnet. |

```sh
pulumi config set sshPublicKey "$(cat "$HOME/.ssh/id_ed25519.pub")"
pulumi config set networkInputFile network.yaml
pulumi config set computeInputFile compute.yaml
pulumi config set okeInputFile flannel.yaml
pulumi config set postgresInputFile postgres.yaml
pulumi config set --secret postgresAdminPassword
```

Set the database secret before previewing, including when upgrading an existing full-stack project. Confirm availability of the selected Kubernetes patch, VM shapes, DB version, and DB shape in your region. The example uses an Oracle Services Network gateway for private access to OCI services. Use an approved private network path and SSH ingress rule to log in to the VM. After deployment, `pulumi stack output postgres --json` shows the DB system ID and connection details.

### Network examples

Run from the Network project directory.

| Input | Deployment |
| --- | --- |
| [private-vcn.yaml](examples/network/private-vcn.yaml) | Two private subnets with a service gateway. |
| [public-private-vcn.yaml](examples/network/public-private-vcn.yaml) | Public edge and private app subnets with internet and NAT gateways. |

```sh
pulumi config set inputFile private-vcn.yaml
```

### Compute examples

Run from the Compute project directory.

| Input | Deployment |
| --- | --- |
| [vm-with-new-vcn.yaml](examples/compute/vm-with-new-vcn.yaml) | One private Linux VM, a new VCN, and a subnet. |
| [single-private-vm.yaml](examples/compute/single-private-vm.yaml) | One private Linux VM on an existing subnet. |
| [replicas-with-data-volumes.yaml](examples/compute/replicas-with-data-volumes.yaml) | Two VMs on an existing subnet with a data volume per replica. |
| [preemptible-vm.yaml](examples/compute/preemptible-vm.yaml) | A preemptible VM on an existing subnet. Choose a supported shape available in your region. |

```sh
pulumi config set sshPublicKey "$(cat "$HOME/.ssh/id_ed25519.pub")"
pulumi config set inputFile vm-with-new-vcn.yaml
```

For the existing-subnet examples, also run `pulumi config set subnetId '<existing-subnet-ocid>'`. The private VM examples require a reachable network path and permitted ingress for SSH.

### OKE examples

Run from the OKE project directory.

| Input | Deployment |
| --- | --- |
| [flannel.yaml](examples/oke/flannel.yaml) | Private API and worker subnets, plus internal and public load balancer roles. |
| [flannel-operator-load-balancers.yaml](examples/oke/flannel-operator-load-balancers.yaml) | Private operator with TCP 6443 access to the private API, and separate NSGs for internal and public workload load balancers. |
| [flannel-preemptible.yaml](examples/oke/flannel-preemptible.yaml) | On-demand system pool and a preemptible batch pool. |
| [vcn-native-existing.json](examples/oke/vcn-native-existing.json) | Existing VCN, Enhanced add-ons, and autoscaling. |
| [vcn-native-dual-stack.yaml](examples/oke/vcn-native-dual-stack.yaml) | VCN-native IPv4/IPv6 networking and a private API. |
| [object-storage.yaml](examples/oke/object-storage.yaml) | Basic private Flannel cluster with one managed pool, suitable for testing a shared state backend. |

```sh
cp flannel.yaml flannel.local.yaml
pulumi config set okeInputFile flannel.local.yaml
```

Edit the copied input for the regional Kubernetes version, available worker shape, and approved API client CIDRs. Keep the Flannel input beside its cloud-init script. See [OKE access, IAM, kubeconfig, and workload Services](docs/deployment.md#deploy-oke-v1).

For the operator and load balancer sample, follow the [operator and load balancer instructions](docs/oke.md#private-operator-and-load-balancers).

### PostgreSQL examples

Run from [examples/postgres](examples/postgres/).

| Input | Deployment |
| --- | --- |
| [private-db.yaml](examples/postgres/private-db.yaml) | One DB node in a new private VCN, with a client NSG rule and daily backups. |
| [existing-network.yaml](examples/postgres/existing-network.yaml) | One DB node on an existing private subnet and NSG, with a custom database configuration. |
| [read-replica-autoscaling.yaml](examples/postgres/read-replica-autoscaling.yaml) | Private DB system with a reader endpoint, CPU and scheduled autoscaling policies, and DB-scoped IAM. |

```sh
pulumi config set compartmentId '<compartment-ocid>'
pulumi config set inputFile private-db.yaml
pulumi config set --secret postgresAdminPassword
```

For the existing-network example, copy the YAML to `existing-network.local.yaml`, fill in `postgres.subnet_id` and `postgres.nsgs.database.existing_id`, and select the copy with `pulumi config set inputFile existing-network.local.yaml`. The SQL client needs a private path and TCP 5432 access to the DB. See [PostgreSQL deployment and settings](docs/postgres.md).

### Preview and apply

```sh
pulumi preview --diff
pulumi up
pulumi stack output --json
```

Review the preview before applying. Use the same backend and stack for future updates. See [changes and deletion protection](docs/deployment.md#changes-and-deletion-protection) before teardown.

## Additional documentation

- [Use the combined Pulumi project](docs/deployment.md) for Network, Compute, and OKE in one stack.
- [Install into your own Python project](pre-requisites.md#install-into-your-own-project) from Git or a local checkout.
- [OKE acceptance evals](evals/oke/README.md) cover the live validation scenarios and evidence requirements.
- [PostgreSQL acceptance evals](evals/postgres/README.md) cover private connectivity, scheduled replica scaling, and OCI IAM checks.
