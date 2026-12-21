# OCI Database with PostgreSQL

The `Postgres` Pulumi component provisions an OCI managed PostgreSQL DB system, with optional database parameter overrides, backup scheduling, maintenance scheduling, a reader endpoint, and native read-replica autoscaling. It attaches to a private subnet from the [Network component](network.md) or an existing subnet OCID. The component can create database NSGs through `NetworkSecurityGroups` or attach existing NSGs from the subnet's VCN. Existing subnets and NSGs are read to validate placement and are managed by their owners.

The [Terraform reference](https://github.com/Umashankar-S/oci_example_postgres) informed the network, shape, storage, and database configuration options. This version uses Pulumi secret config for the database administrator password. OCI receives the password through its `PLAIN_TEXT` credential mode over HTTPS. Pulumi encrypts that input in stack state. Store the password through a secure prompt and use your stack's secrets provider for encryption.

## What gets created

The default deployment creates one protected DB system with one primary node and regionally durable storage. The component creates a VCN when the project input declares one, creates NSGs for entries with managed rules, and attaches any existing NSGs supplied by OCID. The reader endpoint, backup policy, database configuration, autoscaling, and managed IAM policy are optional.

## Run an example

From [examples/postgres](../examples/postgres/), follow the [deployment prerequisites](../pre-requisties.md) for installing the package, setting up the backend, and configuring OCI authentication. Choose an OCI region and compartment with PostgreSQL service access, an available database version and shape, and sufficient node and subnet capacity.

| Input | Resources |
| --- | --- |
| [private-db.yaml](../examples/postgres/private-db.yaml) | New VCN with a private database subnet, a single DB node, a DB NSG allowing clients on the client subnet, and daily backups. |
| [existing-network.yaml](../examples/postgres/existing-network.yaml) | DB on an existing private subnet and NSG, with a custom PostgreSQL parameter. Copy the file to `existing-network.local.yaml` and fill in the private subnet and NSG OCIDs. |
| [read-replica-autoscaling.yaml](../examples/postgres/read-replica-autoscaling.yaml) | New private network, writer and reader endpoints, and a native autoscaling policy with CPU thresholds and a weekday schedule. |

```sh
pulumi config set compartmentId '<compartment-ocid>'
pulumi config set inputFile private-db.yaml
pulumi config set --secret postgresAdminPassword
pulumi preview --diff
```

The existing-network example reads the subnet OCID from `postgres.subnet_id`. To supply it through Pulumi config, remove that YAML field and set `subnetId` in the example project. When using an existing subnet, arrange private connectivity and permit client access to TCP 5432 through OCI network rules. Edit the CIDRs and NSG rules to match your approved clients. Review the preview before `pulumi up`. Deletion protection is on by default. See [teardown instructions](deployment.md#changes-and-deletion-protection) when retiring the deployment.

The combined project in `oci-modules/` accepts `postgresInputFile` and the same secret key. Use `postgresSubnetId` for the existing-subnet stack config in that project. If the combined project's `inputFile` creates a VCN, the PostgreSQL input can reference one of its private subnets by `postgres.subnet_key`.

## Configuration inputs

| Input | Behavior |
| --- | --- |
| `vcn` | Optional same-stack [Network configuration](network.md#configuration-inputs). Set `postgres.subnet_key` to a private subnet declared there. |
| `postgres.compartment_id` | DB and new NSG compartment. Defaults to the stack's `compartmentId`. |
| `display_name`, `description`, `defined_tags`, `freeform_tags` | Optional name, description, and OCI tags. |
| `db_version`, `shape` | Required. Quote the PostgreSQL version in YAML. Set both `ocpus` and `memory_gbs` for a flexible shape. |
| `admin_username` | Required. Supply the password through Pulumi secret config or `admin_password` in Python. |
| `subnet_key`, `subnet_id` | Named private `SubnetRef` or an existing private subnet OCID. |
| `nsgs` | Named NSGs. Supply `existing_id` to reuse a group or `rules` to create one. Rules support CIDR or NSG peers and use the shared NSG schema. |
| `storage` | Defaults to regionally durable OCI optimized storage. For AD-local storage, set `is_regionally_durable: false` and specify an `availability_domain`. Set optional `iops` as a quoted OCI IOPS value. |
| `instance_count`, `reader_endpoint` | Node count including the primary, defaults to one. Reader endpoint defaults to disabled. |
| `backup`, `maintenance_window_start` | Optional automatic backup policy and OCI maintenance window in UTC, such as `FRI 04:00`. Backup kinds are `DAILY`, `WEEKLY`, `MONTHLY`, and `NONE`. Provide a start time and a 1–35 day retention for scheduled backups. Weekly and monthly schedules also require `days_of_the_weeks` (full uppercase weekday names) or `days_of_the_months` (days 1–28). |
| `configuration` | Use `existing_id` for an existing configuration or `overrides` for a new configuration with a string value for each PostgreSQL parameter. |
| `autoscaling` | Optional read-replica capacity bounds and threshold or Quartz cron policies. |
| `iam` | Defaults to `mode: external` for externally managed grants. Set `mode: managed` to create the autoscaling policy and optionally provide its `policy_compartment_id`. |

## Autoscaling lifecycle

Enable `reader_endpoint` for an enabled `autoscaling` policy. `minimum_count`, `maximum_count`, and each scheduled `target_capacity` count read replicas. `instance_count` includes the primary and configures the initial capacity. OCI removes only replicas that OCI autoscaling created. Metric-based policies need an existing reader to produce metrics. Start with a replica or use a scheduled policy to add the first one. OCI supports one threshold policy per metric (`CPU_UTILIZATION` or `DATABASE_CONNECTIONS`) and up to six scheduled policies. [OCI autoscaling behavior](https://docs.oracle.com/en-us/iaas/Content/postgresql/autoscale-read-replicas.htm)

OCI documents a resource principal policy for autoscaling to manage replica private endpoints. Grant `manage virtual-network-family` to the specific DB system principal in each applicable DB, subnet, and NSG compartment. Create the policy in the target compartment or an ancestor. Managed mode creates the DB-scoped policy after OCI assigns the DB system OCID. For a DB spanning compartments, set `policy_compartment_id` to a common ancestor. For a new system that requires the grant before scaling can start, deploy with `autoscaling.is_enabled: false`, wait for the IAM policy to propagate, then enable autoscaling. [OCI resource principal policy example](https://docs.oracle.com/en-us/iaas/Content/postgresql/autoscale-read-replicas.htm#resource-principal-policy-example)

The component sets `ignore_changes=["instanceCount"]` whenever the `autoscaling` block is present, including while disabled. Use `pulumi preview --refresh --diff` after service-managed changes and refresh state before an apply that updates the DB system. Use `autoscaling.is_enabled: false` to pause scaling. OCI preserves its policy when the input is omitted. Disable the service policy and reconcile the current node count before removing the block.

## Outputs

The examples and combined project export `postgres` with the DB system, VCN, subnet, NSG, and configuration IDs, the admin username, primary and reader endpoint lists, the OCI CA certificate, and the autoscaling IAM policy ID and required statements. Each endpoint has an FQDN, private IP address, and port. Connect over a private network path and use the endpoint FQDN and CA certificate for `sslmode=verify-full`. See the [acceptance cases](../evals/postgres/README.md) for live verification.
