"""OCI Database with PostgreSQL and optional read replica autoscaling."""

from collections.abc import Mapping

import pulumi
from pulumi_oci import core, identity, psql

from .network import SubnetRef, Vcn
from .nsg import NetworkSecurityGroups
from .postgres_config import PostgresAutoscaling, PostgresConfig, PostgresProjectConfig


SYSTEM_TYPE = "OCI_OPTIMIZED_STORAGE"


def _autoscaling_args(config: PostgresAutoscaling):
    policies = []
    for name, policy in config.metrics.items():
        rules = [dict(policy.scale_out.model_dump(), direction="SCALE_OUT", operator="GTE")]
        if policy.scale_in:
            rules.append(dict(policy.scale_in.model_dump(), direction="SCALE_IN", operator="LTE"))
        policies.append({"policy_type": "THRESHOLD", "display_name": name, "is_enabled": policy.is_enabled,
                         "metric": {"name": policy.metric, "source": "PREDEFINED"}, "rules": rules})
    for name, policy in config.schedules.items():
        policies.append({"policy_type": "SCHEDULED", "display_name": name, "is_enabled": policy.is_enabled,
                         "target_capacity": policy.target_capacity,
                         "execution_schedule": {"expression": policy.expression, "timezone": policy.timezone}})
    return {"is_enabled": config.is_enabled, "targets": [{
        "scaling_target": "READ_REPLICAS",
        "capacity": {"minimum_count": config.minimum_count, "maximum_count": config.maximum_count},
        "policies": policies,
    }]}


def _subnet_details(subnet_id, invoke):
    def verify_private(subnet):
        if not (subnet.prohibit_public_ip_on_vnic or subnet.prohibit_internet_ingress):
            raise ValueError("PostgreSQL requires a private subnet")
        return subnet

    return core.get_subnet_output(subnet_id=subnet_id, opts=invoke).apply(verify_private)


def _autoscaling_statements(db_id, compartments):
    condition = f"all {{request.principal.type = 'postgresqldbsystem', request.principal.id = '{db_id}'}}"
    scopes = ["in tenancy" if compartment.startswith("ocid1.tenancy.") else f"in compartment id {compartment}"
              for compartment in sorted(set(compartments))]
    return [f"Allow any-user to manage virtual-network-family {scope} where {condition}" for scope in scopes]


def _endpoints(entries):
    return [{"fqdn": entry.fqdn, "ip_address": entry.ip_address, "port": entry.port} for entry in entries or ()]


class Postgres(pulumi.ComponentResource):
    def __init__(
        self, name: str, config: PostgresConfig, *, admin_password: pulumi.Input[str],
        subnet_refs: Mapping[str, SubnetRef] | None = None,
        subnet_id: pulumi.Input[str] | None = None, compartment_id: pulumi.Input[str] | None = None,
        protect: bool = True, opts: pulumi.ResourceOptions | None = None,
    ):
        compartment = config.compartment_id or compartment_id
        if compartment is None or isinstance(compartment, str) and not compartment:
            raise ValueError("postgres.compartment_id: specify a compartment OCID or supply the stack default")
        if isinstance(admin_password, str) and not admin_password:
            raise ValueError("PostgreSQL admin password must be nonempty")
        if subnet_id is not None and (config.subnet_id or config.subnet_key):
            raise ValueError("subnetId conflicts with postgres.subnet_id or postgres.subnet_key")
        subnet = (subnet_refs or {}).get(config.subnet_key) if config.subnet_key else None
        if config.subnet_key and (subnet is None or subnet.type != "private"):
            raise ValueError("postgres.subnet_key must select a private subnet")
        selected_id = subnet.id if subnet else config.subnet_id or subnet_id
        if selected_id is None or isinstance(selected_id, str) and not selected_id.startswith("ocid1.subnet."):
            raise ValueError("select a private subnet using subnet_key or a subnet OCID")

        super().__init__("oci-modules:postgres:Postgres", name, {}, pulumi.ResourceOptions.merge(
            pulumi.ResourceOptions(protect=protect), opts,
        ))
        child = pulumi.ResourceOptions(parent=self)
        invoke = pulumi.InvokeOptions(parent=self)
        lookup = None
        if subnet is None or subnet.vcn_id is None or (config.autoscaling and not subnet.compartment_id):
            lookup = _subnet_details(selected_id, invoke)
        vcn_id = subnet.vcn_id if subnet and subnet.vcn_id is not None else lookup.vcn_id
        # Pass subnet validation to the DB resource even when no NSG is configured.
        verified_subnet = pulumi.Output.all(selected_id, vcn_id).apply(lambda values: values[0])
        groups = NetworkSecurityGroups(
            name, config.nsgs, vcn_id=vcn_id, compartment_id=compartment, opts=child,
        ) if config.nsgs else None

        settings = config.configuration
        config_id = settings.existing_id if settings else None
        if settings and settings.overrides:
            flexible = config.shape.endswith(".Flex")
            config_id = psql.Configuration(
                f"{name}-config", compartment_id=compartment,
                display_name=f"{config.display_name or name}-config", db_version=config.db_version,
                is_flexible=flexible, compatible_shapes=[config.shape] if flexible else None,
                shape=None if flexible else config.shape,
                db_configuration_overrides={"items": [
                    {"config_key": key, "overriden_config_value": value}
                    for key, value in settings.overrides.items()
                ]}, opts=child,
            ).id

        management = psql.DbSystemManagementPolicyArgs(
            backup_policy=config.backup.model_dump(exclude_defaults=True) if config.backup else None,
            maintenance_window_start=config.maintenance_window_start,
            autoscaling_policy=_autoscaling_args(config.autoscaling) if config.autoscaling else None,
        ) if config.backup or config.maintenance_window_start or config.autoscaling else None
        db = psql.DbSystem(
            name, display_name=config.display_name or name, description=config.description,
            compartment_id=compartment, db_version=config.db_version, config_id=config_id,
            shape=config.shape, instance_count=config.instance_count, instance_ocpu_count=config.ocpus,
            instance_memory_size_in_gbs=config.memory_gbs, system_type=SYSTEM_TYPE,
            storage_details=psql.DbSystemStorageDetailsArgs(system_type=SYSTEM_TYPE, **config.storage.model_dump()),
            network_details=psql.DbSystemNetworkDetailsArgs(
                subnet_id=verified_subnet, is_reader_endpoint_enabled=config.reader_endpoint,
                nsg_ids=list(groups.ids.values()) if groups else None,
            ),
            credentials=psql.DbSystemCredentialsArgs(
                username=config.admin_username, password_details=psql.DbSystemCredentialsPasswordDetailsArgs(
                    password_type="PLAIN_TEXT", password=pulumi.Output.secret(admin_password),
                ),
            ),
            management_policy=management, defined_tags=config.defined_tags, freeform_tags=config.freeform_tags,
            opts=pulumi.ResourceOptions(
                parent=self, depends_on=groups.rule_resources if groups else None,
                ignore_changes=["instanceCount"] if config.autoscaling else None,
                additional_secret_outputs=["credentials"],
            ),
        )
        statements = pulumi.Output.from_input([])
        policy_id = None
        if config.autoscaling:
            subnet_compartment = subnet.compartment_id if subnet and subnet.compartment_id else lookup.compartment_id
            nsg_compartments = [
                core.get_network_security_group_output(network_security_group_id=group.existing_id,
                                                       opts=invoke).compartment_id
                for group in config.nsgs.values() if group.existing_id
            ]
            statements = pulumi.Output.all(db.id, compartment, subnet_compartment, *nsg_compartments).apply(
                lambda values: _autoscaling_statements(values[0], values[1:]),
            )
            if config.iam.mode == "managed":
                policy_id = identity.Policy(
                    f"{name}-autoscaling",
                    name=db.id.apply(lambda db_id: f"{name}-autoscaling-{db_id[-12:]}"),
                    compartment_id=config.iam.policy_compartment_id or compartment,
                    description="Permit this PostgreSQL DB system to manage replica network resources",
                    statements=statements, opts=child,
                ).id

        connection = psql.get_db_system_connection_detail_output(db_system_id=db.id, opts=invoke)
        self.outputs = {
            "db_system_id": db.id, "vcn_id": vcn_id, "subnet_id": verified_subnet,
            "nsg_ids": groups.ids if groups else {}, "configuration_id": db.config_id,
            "admin_username": config.admin_username,
            "primary_endpoints": connection.primary_db_endpoints.apply(_endpoints),
            "reader_endpoints": connection.reader_endpoints.apply(_endpoints),
            "ca_certificate": connection.ca_certificate,
            "iam_policy_id": policy_id,
            "required_iam_statements": statements,
        }
        self.register_outputs(self.outputs)


def deploy_postgres(
    name: str, inputs: PostgresProjectConfig, *, admin_password: pulumi.Input[str],
    compartment_id: str | None = None, subnet_id: str | None = None,
    network: Vcn | None = None, protect: bool = True,
) -> Postgres:
    if inputs.vcn is not None:
        if subnet_id is not None:
            raise ValueError("subnetId conflicts with a VCN declared in the PostgreSQL input")
        network = Vcn(f"{name}-network", inputs.vcn, compartment_id=compartment_id, protect=protect)
    return Postgres(
        name, inputs.postgres, admin_password=admin_password, compartment_id=compartment_id,
        subnet_id=subnet_id, subnet_refs=network.subnets if network else None, protect=protect,
    )
