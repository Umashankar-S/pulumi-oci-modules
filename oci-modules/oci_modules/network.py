"""A Pulumi OCI VCN with named subnets and explicit routing and security."""

from dataclasses import dataclass
from ipaddress import IPv6Network

import pulumi
from pulumi_oci import core

from .config import EgressRule, IngressRule, RouteRule, VcnConfig, ipv4_cidr, network_cidr


DEFAULT_ROUTE = "0.0.0.0/0"
GATEWAY_OCIDS = {"internetgateway": "internet", "natgateway": "nat", "servicegateway": "service", "drg": "drg"}


@dataclass(frozen=True)
class SubnetRef:
    id: pulumi.Input[str]
    cidr: str
    type: str
    vcn_id: pulumi.Input[str] | None = None
    compartment_id: str | None = None
    ipv6_cidrs: pulumi.Input[list[str]] | None = None
    prohibit_internet_ingress: bool | None = None


def _gateway_kind(target: str) -> str:
    if target.startswith("ocid1."):
        return GATEWAY_OCIDS.get(target.split(".")[1], "external")
    return target


def _validate_routes(path, rules, enabled, subnet_type=None):
    destinations = set()
    kinds = set()
    internet_default = False
    for index, rule in enumerate(rules):
        rule_path = f"{path}[{index}]"
        target, kind = rule.target, _gateway_kind(rule.target)
        if target.startswith("ocid1."):
            if kind == "drg" and target != enabled.get("drg"):
                raise ValueError(f"{rule_path}.target: use the attached DRG or the 'drg' key")
        elif target not in enabled:
            raise ValueError(f"{rule_path}.target: unavailable gateway {target!r}")
        if (kind == "service") != (rule.destination_type == "SERVICE_CIDR_BLOCK"):
            raise ValueError(f"{rule_path}: service routes require a Service Gateway and SERVICE_CIDR_BLOCK")
        if subnet_type == "private" and kind == "internet":
            raise ValueError(f"{rule_path}: private subnets cannot route directly to an Internet Gateway")
        destination = rule.destination if rule.destination_type == "CIDR_BLOCK" else "osn"
        if kind == "nat" and rule.destination_type == "CIDR_BLOCK" and network_cidr(destination).version == 6:
            raise ValueError(f"{rule_path}: NAT Gateway routes support IPv4 only")
        if destination in destinations:
            raise ValueError(f"{rule_path}.destination: duplicate route to {destination!r}")
        destinations.add(destination)
        kinds.add(kind)
        if kind == "internet" and destination == DEFAULT_ROUTE:
            internet_default = True
    if internet_default and "service" in kinds:
        raise ValueError(f"{path}: an Internet Gateway default route conflicts with an OSN Service Gateway route")


def _subnet_routes(config: VcnConfig):
    subnets = config.subnets
    has_public = any(subnet.type == "public" for subnet in subnets.values())
    has_private = any(subnet.type == "private" for subnet in subnets.values())
    explicit_rules = [rule for table in config.route_tables.values() for rule in table.rules]
    explicit_rules.extend(rule for subnet in subnets.values() for rule in subnet.route_rules)
    uses_service = any(rule.target == "service" for rule in explicit_rules)
    enabled = {}
    for key, active in (
        ("internet", has_public and config.gateways.internet.enabled),
        ("nat", has_private and config.gateways.nat.enabled),
        ("service", (has_private or uses_service) and config.gateways.service.enabled),
    ):
        if active:
            enabled[key] = None
    if config.gateways.drg.mode != "disabled":
        enabled["drg"] = config.gateways.drg.existing_drg_id

    vcn_networks = [ipv4_cidr(cidr) for cidr in config.cidrs]
    for index, network in enumerate(vcn_networks):
        if any(network.overlaps(previous) for previous in vcn_networks[:index]):
            raise ValueError(f"vcn.cidrs[{index}]: {network} overlaps another VCN CIDR")

    for key, table in config.route_tables.items():
        _validate_routes(f"vcn.route_tables.{key}.rules", table.rules, enabled)

    networks = {}
    dns_labels = set()
    routes = {}
    for key, subnet in subnets.items():
        path = f"vcn.subnets.{key}"
        network = ipv4_cidr(subnet.cidr)
        if not any(network.subnet_of(vcn_network) for vcn_network in vcn_networks):
            raise ValueError(f"{path}.cidr: {network} must be within a VCN CIDR")
        for other_key, other_network in networks.items():
            if network.overlaps(other_network):
                raise ValueError(f"{path}.cidr: overlaps vcn.subnets.{other_key}.cidr")
        networks[key] = network
        if subnet.dns_label:
            if not config.dns_label:
                raise ValueError(f"{path}.dns_label: specify vcn.dns_label to enable subnet DNS labels")
            if subnet.dns_label.lower() in dns_labels:
                raise ValueError(f"{path}.dns_label: subnet DNS labels must be unique in the VCN")
            dns_labels.add(subnet.dns_label.lower())

        for list_key in subnet.security_list_keys or []:
            if list_key not in config.security_lists:
                raise ValueError(f"{path}.security_list_keys: unknown security list {list_key!r}")
        for list_id in subnet.security_list_ids or []:
            if not list_id.startswith("ocid1.securitylist."):
                raise ValueError(f"{path}.security_list_ids: {list_id!r} must be a security list OCID")

        if subnet.route_table_id:
            if not subnet.route_table_id.startswith("ocid1.routetable."):
                raise ValueError(f"{path}.route_table_id: expected a route table OCID")
            continue
        if subnet.route_table_key:
            if subnet.route_table_key not in config.route_tables:
                raise ValueError(f"{path}.route_table_key: unknown route table {subnet.route_table_key!r}")
            rules = config.route_tables[subnet.route_table_key].rules
        else:
            rules = list(subnet.route_rules)
            if subnet.default_routes:
                internet_target = "internet" if subnet.type == "public" else "nat"
                if internet_target in enabled:
                    rules.append(RouteRule(destination=DEFAULT_ROUTE, target=internet_target))
                if subnet.type == "private" and "service" in enabled:
                    rules.append(RouteRule(destination="osn", destination_type="SERVICE_CIDR_BLOCK", target="service"))
        _validate_routes(f"{path}.route_rules", rules, enabled, subnet.type)
        if subnet.type == "public" and any(_gateway_kind(rule.target) == "internet" for rule in rules) and any(
            _gateway_kind(rule.target) == "service" for rule in rules
        ):
            raise ValueError(f"{path}: an Internet Gateway route conflicts with an OSN Service Gateway route")
        routes[key] = rules
    return enabled, routes


def _validate_ipv6(config: VcnConfig):
    prefixes = [IPv6Network(entry.ipv6cidr_block) for entry in config.ipv6_byo_prefixes]
    for index, prefix in enumerate(prefixes):
        if any(prefix.overlaps(previous) for previous in prefixes[:index]):
            raise ValueError(f"vcn.ipv6_byo_prefixes: {prefix} overlaps another VCN prefix")
    for cidr in config.ipv6_private_cidrs:
        prefix = IPv6Network(cidr)
        if (not prefix.subnet_of(IPv6Network("fc00::/7")) and not prefix.is_global) or prefix.prefixlen > 64:
            raise ValueError("vcn.ipv6_private_cidrs: use OCI-supported ULA or internal global prefixes /64 or larger")
        if any(prefix.overlaps(previous) for previous in prefixes):
            raise ValueError(f"vcn.ipv6_private_cidrs: {prefix} overlaps another VCN prefix")
        prefixes.append(prefix)
    claimed = set()
    for key, subnet in config.subnets.items():
        if subnet.ipv6_cidr:
            prefix = IPv6Network(subnet.ipv6_cidr)
            if not any(prefix.subnet_of(parent) for parent in prefixes):
                raise ValueError(f"vcn.subnets.{key}.ipv6_cidr: use a /64 within an explicit VCN prefix")
            selection = prefix
        elif subnet.ipv6_prefix_index is not None:
            if not config.ipv6_oracle_gua:
                raise ValueError(f"vcn.subnets.{key}.ipv6_prefix_index: enable ipv6_oracle_gua")
            selection = subnet.ipv6_prefix_index
        else:
            continue
        if selection in claimed:
            raise ValueError(f"vcn.subnets.{key}: duplicate IPv6 /64 allocation")
        claimed.add(selection)


def _oracle_subnet_prefix(prefixes, index, explicit):
    candidates = [IPv6Network(prefix) for prefix in prefixes or []
                  if IPv6Network(prefix).is_global and IPv6Network(prefix) not in explicit]
    if len(candidates) != 1 or candidates[0].prefixlen != 56:
        raise ValueError("Expected one Oracle-allocated IPv6 /56 prefix on the VCN")
    return [str(IPv6Network((int(candidates[0].network_address) + (index << 64), 64)))]


def _security_rule(rule: IngressRule | EgressRule):
    props = rule.model_dump(exclude_none=True, exclude={"destination_ports", "source_ports"})
    if rule.destination_ports or rule.source_ports:
        ports = rule.destination_ports.model_dump() if rule.destination_ports else {}
        if rule.source_ports:
            ports["source_port_range"] = rule.source_ports.model_dump()
        props["tcp_options" if rule.protocol == "6" else "udp_options"] = ports
    return props


def _associated_resource(resources, requested_id, path):
    def validate(items):
        for item in items:
            if item.id == requested_id:
                return item
        raise ValueError(f"{path}: {requested_id!r} does not belong to this VCN and compartment")

    return resources.apply(validate)


def _default_egress(cidr, service_labels):
    return [
        _security_rule(EgressRule(protocol="1", destination=cidr, icmp_options={"type": 8})),
        _security_rule(EgressRule(
            protocol="6", destination=cidr, destination_ports={"min": 22, "max": 22},
        )),
        *[_security_rule(EgressRule(
            protocol="6", destination=label, destination_type="SERVICE_CIDR_BLOCK",
            destination_ports={"min": 443, "max": 443},
        )) for label in service_labels],
    ]


class Vcn(pulumi.ComponentResource):
    def __init__(
        self, name: str, config: VcnConfig, *, compartment_id: str | None = None,
        protect: bool = True, opts: pulumi.ResourceOptions | None = None,
    ):
        compartment = config.compartment_id or compartment_id
        if not compartment:
            raise ValueError("vcn.compartment_id: specify a compartment OCID or supply the stack default")
        enabled, subnet_routes = _subnet_routes(config)
        _validate_ipv6(config)
        super().__init__("oci-modules:network:Vcn", name, {}, pulumi.ResourceOptions.merge(
            pulumi.ResourceOptions(protect=protect), opts,
        ))
        child = pulumi.ResourceOptions(parent=self)
        invoke = pulumi.InvokeOptions(parent=self)
        tags = config.model_dump(include={"defined_tags", "freeform_tags"}, exclude_none=True)
        custom_v6 = bool(config.ipv6_private_cidrs or config.ipv6_byo_prefixes)
        vcn = core.Vcn(
            f"{name}-vcn", compartment_id=compartment, cidr_blocks=config.cidrs,
            is_ipv6enabled=True if config.ipv6_oracle_gua or custom_v6 else None,
            is_oracle_gua_allocation_enabled=config.ipv6_oracle_gua if custom_v6 else None,
            ipv6private_cidr_blocks=config.ipv6_private_cidrs or None,
            byoipv6cidr_details=[core.VcnByoipv6cidrDetailArgs(**entry.model_dump())
                                for entry in config.ipv6_byo_prefixes] or None,
            display_name=config.display_name or name, dns_label=config.dns_label, opts=child, **tags,
        )
        self.vcn_id = vcn.id
        self.ipv6_cidrs = vcn.ipv6cidr_blocks
        self.gateways = {}
        self.drg_attachment_id = None
        gateway_args = dict(compartment_id=compartment, vcn_id=vcn.id, opts=child, **tags)
        if "internet" in enabled:
            self.gateways["internet"] = core.InternetGateway(
                f"{name}-internet", enabled=True, **gateway_args,
            ).id
        if "nat" in enabled:
            self.gateways["nat"] = core.NatGateway(f"{name}-nat", **gateway_args).id
        osn_label = None
        needs_osn_label = "service" in enabled or any(
            rule.destination_type == "SERVICE_CIDR_BLOCK" and rule.destination == "osn"
            for table in config.route_tables.values() for rule in table.rules
        ) or any(
            rule.destination_type == "SERVICE_CIDR_BLOCK" and rule.destination == "osn"
            for rules in subnet_routes.values() for rule in rules
        )
        if needs_osn_label:
            osn = [service for service in core.get_services(opts=invoke).services
                   if service.name.startswith("All ") and service.name.endswith(" Services In Oracle Services Network")]
            if len(osn) != 1:
                raise ValueError("vcn.gateways.service: expected one regional 'All Services' OSN label")
            osn_label = osn[0].cidr_block
        if "service" in enabled:
            self.gateways["service"] = core.ServiceGateway(
                f"{name}-service", services=[core.ServiceGatewayServiceArgs(service_id=osn[0].id)],
                **gateway_args,
            ).id
        if "drg" in enabled:
            drg_id = enabled["drg"]
            if config.gateways.drg.mode == "create":
                drg_id = core.Drg(f"{name}-drg", compartment_id=compartment, opts=child, **tags).id
            self.gateways["drg"] = drg_id
            self.drg_attachment_id = core.DrgAttachment(
                f"{name}-drg-attachment", drg_id=drg_id, opts=child, **tags,
                network_details=core.DrgAttachmentNetworkDetailsArgs(type="VCN", id=vcn.id),
            ).id

        self.route_tables = {"shared": {}, "subnets": {}}

        def create_route_table(table_name, rules, display_name=None):
            entries = []
            for rule in rules:
                target = self.gateways.get(rule.target, rule.target)
                if _gateway_kind(rule.target) == "drg":
                    target = pulumi.Output.all(target, self.drg_attachment_id).apply(lambda ids: ids[0])
                destination = osn_label if rule.destination_type == "SERVICE_CIDR_BLOCK" and rule.destination == "osn" else rule.destination
                if rule.target == "service" and destination != osn_label:
                    raise ValueError(f"{table_name}: use 'osn' or the enabled regional OSN service CIDR label")
                entries.append(core.RouteTableRouteRuleArgs(
                    destination=destination, destination_type=rule.destination_type,
                    network_entity_id=target, description=rule.description,
                ))
            return core.RouteTable(table_name, display_name=display_name, route_rules=entries, **gateway_args).id

        for key, table in config.route_tables.items():
            self.route_tables["shared"][key] = create_route_table(f"{name}-route-shared-{key}", table.rules)

        self.security_lists = {"shared": {}, "subnets": {}}

        def create_security_list(list_name, rules):
            return core.SecurityList(
                list_name, ingress_security_rules=[_security_rule(rule) for rule in rules.ingress],
                egress_security_rules=[_security_rule(rule) for rule in rules.egress], **gateway_args,
            ).id

        for key, rules in config.security_lists.items():
            self.security_lists["shared"][key] = create_security_list(f"{name}-security-shared-{key}", rules)

        existing_tables = existing_lists = None
        if any(subnet.route_table_id for subnet in config.subnets.values()):
            existing_tables = core.get_route_tables_output(compartment_id=compartment, vcn_id=vcn.id, opts=invoke).route_tables
        if any(subnet.security_list_ids for subnet in config.subnets.values()):
            existing_lists = core.get_security_lists_output(compartment_id=compartment, vcn_id=vcn.id, opts=invoke).security_lists

        self.subnets: dict[str, SubnetRef] = {}
        for key, subnet in config.subnets.items():
            path = f"vcn.subnets.{key}"
            subnet_name = subnet.display_name or key
            name_prefix = subnet_name[:8]
            external_table = None
            if subnet.route_table_id:
                external_table = _associated_resource(existing_tables, subnet.route_table_id, f"{path}.route_table_id")
                route_id = external_table.id
            elif subnet.route_table_key:
                route_id = self.route_tables["shared"][subnet.route_table_key]
            else:
                route_id = create_route_table(
                    f"{name}-route-subnet-{key}", subnet_routes[key], display_name=f"{name_prefix}-rt",
                )
            self.route_tables["subnets"][key] = route_id

            list_ids = [self.security_lists["shared"][list_key] for list_key in subnet.security_list_keys or []]
            list_ids.extend(_associated_resource(existing_lists, list_id, f"{path}.security_list_ids").id
                            for list_id in subnet.security_list_ids or [])
            if not list_ids:
                service_labels = []
                if subnet.type == "private" and external_table is not None:
                    service_labels = external_table.route_rules.apply(lambda rules: [
                        rule.destination for rule in rules if rule.destination_type == "SERVICE_CIDR_BLOCK"
                        and rule.network_entity_id.startswith("ocid1.servicegateway.")
                    ])
                elif subnet.type == "private":
                    service_labels = [osn_label if rule.destination == "osn" else rule.destination
                                      for rule in subnet_routes[key] if rule.destination_type == "SERVICE_CIDR_BLOCK"]
                extra_egress = [_security_rule(rule) for rule in subnet.egress_rules]
                list_ids = [core.SecurityList(
                    f"{name}-security-subnet-{key}", **gateway_args,
                    display_name=f"{name_prefix}-sl",
                    ingress_security_rules=[
                        _security_rule(IngressRule(protocol="1", source=subnet.cidr, icmp_options={"type": 8})),
                        *(_security_rule(rule) for rule in subnet.ingress_rules),
                    ],
                    egress_security_rules=pulumi.Output.from_input(service_labels).apply(
                        lambda labels, cidr=subnet.cidr, extra=extra_egress: _default_egress(cidr, labels) + extra,
                    ),
                ).id]
            self.security_lists["subnets"][key] = list_ids

            ipv6_cidrs = [subnet.ipv6_cidr] if subnet.ipv6_cidr else None
            if subnet.ipv6_prefix_index is not None:
                explicit = {IPv6Network(cidr) for cidr in config.ipv6_private_cidrs}
                explicit.update(IPv6Network(entry.ipv6cidr_block) for entry in config.ipv6_byo_prefixes)
                ipv6_cidrs = self.ipv6_cidrs.apply(
                    lambda prefixes, index=subnet.ipv6_prefix_index, exclude=explicit:
                        _oracle_subnet_prefix(prefixes, index, exclude),
                )
            private = subnet.type == "private"
            # OCI uses the IPv6-capable flag to set the corresponding IPv4 flag.
            # Keep the IPv4-only property for existing callers.
            use_ingress_flag = ipv6_cidrs is not None or subnet.prohibit_internet_ingress is not None
            if subnet.prohibit_internet_ingress is not None and subnet.prohibit_internet_ingress != private:
                raise ValueError(f"{path}.prohibit_internet_ingress: must agree with the subnet type")
            resource = core.Subnet(
                f"{name}-subnet-{key}", cidr_block=subnet.cidr,
                prohibit_public_ip_on_vnic=None if use_ingress_flag else private,
                ipv6cidr_blocks=ipv6_cidrs, prohibit_internet_ingress=private if use_ingress_flag else None,
                display_name=subnet_name, dns_label=subnet.dns_label,
                route_table_id=route_id, security_list_ids=list_ids, **gateway_args,
            )
            self.subnets[key] = SubnetRef(
                resource.id, subnet.cidr, subnet.type, vcn.id, compartment, ipv6_cidrs,
                private if use_ingress_flag else None,
            )

        self.register_outputs({
            "vcn_id": self.vcn_id,
            "ipv6_cidrs": self.ipv6_cidrs,
            "subnets": {key: {"id": subnet.id, "cidr": subnet.cidr, "type": subnet.type,
                               "vcn_id": subnet.vcn_id, "ipv6_cidrs": subnet.ipv6_cidrs,
                               "compartment_id": subnet.compartment_id,
                               "prohibit_internet_ingress": subnet.prohibit_internet_ingress}
                        for key, subnet in self.subnets.items()},
            "route_tables": self.route_tables,
            "security_lists": self.security_lists,
            "gateways": self.gateways,
            "drg_attachment_id": self.drg_attachment_id,
        })
