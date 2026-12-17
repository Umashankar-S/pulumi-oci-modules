"""OKE subnet placement, routing and security rule generation."""

from collections.abc import Mapping
from dataclasses import dataclass
from ipaddress import IPv4Network, IPv6Network

import pulumi
from pulumi_oci import core

from .config import RouteRule, SecurityListConfig, SubnetConfig, VcnConfig, ipv4_cidr, network_cidr
from .network import DEFAULT_ROUTE, _gateway_kind, _subnet_routes
from .nsg import NsgConfig, NsgRule
from .oke_config import Flannel, OkeConfig, VcnNative

_OSN = RouteRule(destination="osn", destination_type="SERVICE_CIDR_BLOCK", target="service")
_ROLE_INDEX = {"api": 0, "workers": 1, "operator": 2, "internal_lb": 3, "public_lb": 4, "pods": 5}


@dataclass(frozen=True)
class ExistingOkeNetwork:
    vcn_id: pulumi.Input[str]
    subnet_ids: Mapping[str, pulumi.Input[str]]


@dataclass(frozen=True)
class SubnetDetails:
    cidr: str
    ipv6_cidrs: list[str]
    public: bool
    compartment: str
    availability_domain: str | None = None
    prohibit_internet_ingress: bool = False
    public_ipv6_prefix: bool = False
    oracle_prefix_pending: bool = False


def _dual_role(config, role):
    return config.dual_stack and role != "internal_lb" and role != "operator"


def _required_visibility(config, role):
    if _dual_role(config, role) or role == "public_lb" or (role == "api" and config.api.public):
        return "public"
    if role in {"pods", "internal_lb", "operator"}:
        return "private"
    return None


def _internet_requested(config, role):
    return (role == "api" and config.api.public or role == "public_lb"
            or role == "workers" and config.worker_internet_egress
            or role == "pods" and config.pod_internet_egress
            or role == "operator" and config.operator.internet_egress)


def _required_osn(role):
    return role in {"api", "workers", "pods", "operator"}


def _generated_routes(config, role, public, dual, has_public_prefix):
    if public and _internet_requested(config, role):
        routes = [RouteRule(destination=DEFAULT_ROUTE, target="internet")]
        if dual and has_public_prefix:
            routes.append(RouteRule(destination="::/0", target="internet"))
        return routes
    routes = [_OSN] if _required_osn(role) else []
    if not public and _internet_requested(config, role):
        routes.append(RouteRule(destination=DEFAULT_ROUTE, target="nat"))
    return routes


def _check_routes(config, key, role, details, rules):
    path = f"network.subnets.{key}"
    v4_internet = False
    v4_igw = False
    v6_internet = False
    v6_igw = False
    osn = False
    drg = False
    for rule in rules:
        target = rule.target if isinstance(rule, RouteRule) else rule.network_entity_id
        kind = _gateway_kind(target)
        if rule.destination_type == "SERVICE_CIDR_BLOCK":
            if kind == "service" and (rule.destination == "osn" or rule.destination.startswith("all-")):
                osn = True
            continue
        destination = network_cidr(rule.destination)
        v4_internet |= destination == IPv4Network(DEFAULT_ROUTE) and kind in {"nat", "internet"}
        v4_igw |= destination == IPv4Network(DEFAULT_ROUTE) and kind == "internet"
        v6_internet |= destination == IPv6Network("::/0") and kind == "internet"
        v6_igw |= destination.version == 6 and kind == "internet"
        drg |= destination.version == 4 and kind == "drg"

    if _required_osn(role) and not (osn or v4_internet):
        if not drg:
            raise ValueError(f"{path}: add a route to regional OSN through a Service or internet-capable gateway")
        pulumi.log.warn(f"{path}: confirm the DRG path reaches all required regional OCI service endpoints")
    if _internet_requested(config, role):
        if role in {"api", "public_lb"} and not v4_igw:
            raise ValueError(f"{path}: public IPv4 ingress requires a default Internet Gateway route")
        if not v4_internet:
            if not drg:
                raise ValueError(f"{path}: the selected egress requires an IPv4 internet route")
            pulumi.log.warn(f"{path}: confirm the DRG path provides the required internet egress")
    if _dual_role(config, role) and role in {"api", "public_lb"}:
        if _internet_requested(config, role):
            if (role == "public_lb" or any(network_cidr(cidr).version == 6 for cidr in config.api.client_cidrs)):
                if not v6_internet or details.prohibit_internet_ingress:
                    raise ValueError(f"{path}: public IPv6 ingress requires a public ::/0 Internet Gateway route")
                if not details.public_ipv6_prefix:
                    raise ValueError(f"{path}: public IPv6 ingress requires an internet-routable IPv6 prefix")
        elif v6_igw and not details.prohibit_internet_ingress and details.public_ipv6_prefix:
            raise ValueError(f"{path}: remove the IPv6 Internet Gateway route for the private API")


def _check_subnet(config, key, role, details):
    path = f"network.subnets.{key}"
    visibility = _required_visibility(config, role)
    if visibility and details.public != (visibility == "public"):
        raise ValueError(f"{path}: {role} requires a {visibility} subnet for this topology")
    if _dual_role(config, role) and not (details.ipv6_cidrs or details.oracle_prefix_pending):
        raise ValueError(f"{path}: {role} requires a dual-stack subnet")
    if _dual_role(config, role) and details.prohibit_internet_ingress:
        raise ValueError(f"{path}: {role} must permit public subnet placement on both families")
    if details.availability_domain and role != "workers":
        raise ValueError(f"{path}: {role} requires a regional subnet")
    if details.prohibit_internet_ingress and (role == "public_lb" or role == "api" and config.api.public):
        raise ValueError(f"{path}: the subnet prohibits internet ingress")


def validate_cluster_cidrs(config, cidrs):
    services = ipv4_cidr(config.services_cidr or "10.96.0.0/16")
    pod_cidr = ipv4_cidr(config.flannel_pods_cidr or "10.244.0.0/16") if config.cni == Flannel else None
    for logical_name, network in (("services_cidr", services), ("flannel_pods_cidr", pod_cidr)):
        if network is not None and any(network.overlaps(ipv4_cidr(cidr)) for cidr in cidrs):
            raise ValueError(f"{logical_name}: {network} overlaps a VCN IPv4 CIDR")
    if pod_cidr and services.overlaps(pod_cidr):
        raise ValueError("flannel_pods_cidr overlaps services_cidr")


def managed_vcn_config(config: OkeConfig, compartment: str) -> VcnConfig:
    vcn = (config.network.vcn or VcnConfig()).model_copy(deep=True)
    if vcn.compartment_id and vcn.compartment_id != compartment:
        raise ValueError("network.vcn.compartment_id differs from network_compartment_id")
    vcn.compartment_id = compartment
    if vcn.defined_tags is None:
        vcn.defined_tags = config.defined_tags
    if vcn.freeform_tags is None:
        vcn.freeform_tags = config.freeform_tags
    validate_cluster_cidrs(config, vcn.cidrs)
    parent = ipv4_cidr(vcn.cidrs[0])
    if config.dual_stack and not vcn.ipv6_private_cidrs and not vcn.ipv6_byo_prefixes:
        vcn.ipv6_oracle_gua = True
    existing_roles = set(vcn.subnets) & set(config.subnet_roles)
    for key, role in config.subnet_roles.items():
        subnet = vcn.subnets.get(key)
        if subnet is None:
            index = _ROLE_INDEX.get(key)
            if index is None or parent.prefixlen > 19:
                raise ValueError(f"network.vcn.subnets.{key}: provide an explicit subnet CIDR")
            prefix = 20 if role == "pods" else 24
            cidr_index = 1 if role == "pods" else index
            cidr = IPv4Network((int(parent.network_address) + (cidr_index << (32 - prefix)), prefix))
            subnet = SubnetConfig(cidr=str(cidr))
            vcn.subnets[key] = subnet
        if "type" not in subnet.model_fields_set and subnet.prohibit_internet_ingress is None:
            subnet.type = _required_visibility(config, role) or "private"

        dual = _dual_role(config, role)
        if dual and subnet.ipv6_cidr is None and subnet.ipv6_prefix_index is None:
            index = _ROLE_INDEX.get(key)
            if key in existing_roles or index is None or not vcn.ipv6_oracle_gua:
                raise ValueError(f"network.vcn.subnets.{key}: specify ipv6_cidr or ipv6_prefix_index for dual stack")
            subnet.ipv6_prefix_index = index
        ipv6_cidrs = [subnet.ipv6_cidr] if subnet.ipv6_cidr else []
        details = SubnetDetails(subnet.cidr, ipv6_cidrs, subnet.type == "public", compartment,
                                prohibit_internet_ingress=bool(subnet.prohibit_internet_ingress),
                                public_ipv6_prefix=_public_ipv6_prefix(subnet, vcn),
                                oracle_prefix_pending=subnet.ipv6_prefix_index is not None and vcn.ipv6_oracle_gua)
        _check_subnet(config, key, role, details)
        if (not subnet.route_table_id and not subnet.route_table_key and "default_routes" not in subnet.model_fields_set):
            subnet.default_routes = False
            subnet.route_rules = [*_generated_routes(config, role, details.public, dual,
                                                     details.public_ipv6_prefix), *subnet.route_rules]
        if subnet.route_table_id or subnet.security_list_ids:
            raise ValueError(f"network.vcn.subnets.{key}: use named route tables and security lists in a new VCN")
        if not subnet.security_list_keys:
            if role == "api":
                _validate_api_ingress(config, subnet.ingress_rules, "network.vcn.subnets.api.ingress_rules")
            if not subnet.ingress_rules and not subnet.egress_rules:
                if "oke-baseline" not in vcn.security_lists:
                    vcn.security_lists["oke-baseline"] = SecurityListConfig()
                subnet.security_list_keys = ["oke-baseline"]
        elif role == "api":
            for list_key in subnet.security_list_keys:
                if list_key in vcn.security_lists:
                    _validate_api_ingress(config, vcn.security_lists[list_key].ingress,
                                          f"network.vcn.security_lists.{list_key}.ingress")

    _, routes = _subnet_routes(vcn)
    used_targets = {_gateway_kind(rule.target) for rules in routes.values() for rule in rules}
    used_targets.update(_gateway_kind(rule.target) for table in vcn.route_tables.values() for rule in table.rules)
    for gateway in ("internet", "nat", "service"):
        if gateway not in used_targets and gateway not in vcn.gateways.model_fields_set:
            getattr(vcn.gateways, gateway).enabled = False
    for key, role in config.subnet_roles.items():
        subnet = vcn.subnets[key]
        prefixes = [subnet.ipv6_cidr] if subnet.ipv6_cidr else []
        _check_routes(config, key, role, SubnetDetails(
            subnet.cidr, prefixes, subnet.type == "public", compartment,
            prohibit_internet_ingress=bool(subnet.prohibit_internet_ingress),
            public_ipv6_prefix=_public_ipv6_prefix(subnet, vcn),
        ), routes[key])
    return vcn


def _public_ipv6_prefix(subnet, vcn):
    if subnet.ipv6_prefix_index is not None:
        return vcn.ipv6_oracle_gua
    return bool(subnet.ipv6_cidr and any(
        IPv6Network(subnet.ipv6_cidr).subnet_of(IPv6Network(entry.ipv6cidr_block)) for entry in vcn.ipv6_byo_prefixes
    ))


def _validate_api_ingress(config, rules, path, internal_peers=()):
    allowed = [network_cidr(cidr) for cidr in (*config.api.client_cidrs, *internal_peers)]
    for rule in rules:
        if rule.protocol not in {"6", "all"}:
            continue
        ports = getattr(rule, "tcp_options", None)
        if isinstance(ports, (list, tuple)):
            ports = ports[0] if ports else None
        port_range = getattr(rule, "destination_ports", None)
        if ports and port_range is None:
            port_range = getattr(ports, "destination_port_range", None)
            if isinstance(port_range, (list, tuple)):
                port_range = port_range[0] if port_range else None
            if port_range is None and getattr(ports, "min", None) is not None:
                port_range = ports
        if port_range is not None and not port_range.min <= 6443 <= port_range.max:
            continue
        if rule.source_type == "NETWORK_SECURITY_GROUP":
            pulumi.log.warn(f"{path}: verify {rule.source} only contains approved API clients")
            continue
        if rule.source_type != "CIDR_BLOCK":
            continue
        source = network_cidr(rule.source)
        if not any(source.version == network.version and source.subnet_of(network) for network in allowed):
            raise ValueError(f"{path}: ingress from {source} permits TCP 6443 outside the API allowlist")


def inspect_existing(config, vcn_id, subnet_ids, invoke, expected_network_compartment=None):
    vcn = core.get_vcn(vcn_id=vcn_id, opts=invoke)
    if expected_network_compartment is not None and vcn.compartment_id != expected_network_compartment:
        raise ValueError("network_compartment_id does not match the supplied VCN")
    if config.dual_stack and not vcn.ipv6cidr_blocks:
        raise ValueError("network.vcn_id: the VCN has no IPv6 prefix")
    validate_cluster_cidrs(config, vcn.cidr_blocks or [vcn.cidr_block])
    subnets = {}
    records = {}
    route_tables = {}
    security_lists = {}
    for key, role in config.subnet_roles.items():
        subnet = core.get_subnet(subnet_id=subnet_ids[key], opts=invoke)
        if subnet.vcn_id != vcn_id:
            raise ValueError(f"network.subnet_ids.{key}: subnet must belong to {vcn_id}")
        details = SubnetDetails(
            subnet.cidr_block, list(subnet.ipv6cidr_blocks or ([subnet.ipv6cidr_block] if subnet.ipv6cidr_block else [])),
            not subnet.prohibit_public_ip_on_vnic, subnet.compartment_id, subnet.availability_domain,
            bool(subnet.prohibit_internet_ingress),
            any(IPv6Network(cidr).is_global for cidr in subnet.ipv6cidr_blocks or
                ([subnet.ipv6cidr_block] if subnet.ipv6cidr_block else [])),
        )
        _check_subnet(config, key, role, details)
        if subnet.compartment_id not in route_tables:
            route_tables[subnet.compartment_id] = {}
            for compartment in dict.fromkeys((subnet.compartment_id, vcn.compartment_id)):
                route_tables[subnet.compartment_id].update({
                    table.id: table for table in core.get_route_tables(
                        compartment_id=compartment, vcn_id=vcn_id, opts=invoke,
                    ).route_tables
                })
        table = route_tables[subnet.compartment_id].get(subnet.route_table_id)
        if table is None:
            pulumi.log.warn(f"network.subnet_ids.{key}: verify routes; route table {subnet.route_table_id} was not visible")
        else:
            _check_routes(config, key, role, details, table.route_rules)
        records[key] = subnet
        subnets[key] = details

    api = records["api"]
    peers = [cidr for key, role in config.subnet_roles.items() if role in {"workers", "pods", "operator"}
             for cidr in [subnets[key].cidr, *subnets[key].ipv6_cidrs]]
    for compartment in dict.fromkeys((api.compartment_id, vcn.compartment_id)):
        security_lists.update({item.id: item for item in core.get_security_lists(
            compartment_id=compartment, vcn_id=vcn_id, opts=invoke,
        ).security_lists})
    for security_list_id in api.security_list_ids:
        existing = security_lists.get(security_list_id)
        if existing is None:
            pulumi.log.warn(f"network.subnet_ids.api: verify ingress in security list {security_list_id}")
        else:
            _validate_api_ingress(config, existing.ingress_security_rules,
                                  f"security list {security_list_id}", peers)
    if config.network.nsg_ids.get("api"):
        group_id = config.network.nsg_ids["api"]
        result = core.get_network_security_group_security_rules(
            network_security_group_id=group_id, direction="INGRESS", opts=invoke,
        )
        _validate_api_ingress(config, result.security_rules, f"NSG {group_id}", peers)
    return {"subnets": subnets, "vcn_compartment": vcn.compartment_id}


def oke_nsgs(config: OkeConfig, osn_label: str) -> dict[str, NsgConfig]:
    tags = config.model_dump(include={"defined_tags", "freeform_tags"}, exclude_none=True)
    groups = {role: NsgConfig(**tags) for role in set(config.subnet_roles.values())}
    for role, group_id in config.network.nsg_ids.items():
        if role not in groups:
            raise ValueError(f"network.nsg_ids.{role}: this role is not enabled")
        groups[role] = NsgConfig(existing_id=group_id)

    def rule(group, key, direction, peer, *, protocol="6", low=None, high=None, icmp=None, peer_type="CIDR_BLOCK"):
        if groups[group].existing_id:
            return
        groups[group].rules[key] = NsgRule(
            direction=direction, protocol=protocol, peer=peer, peer_type=peer_type,
            destination_ports={"min": low, "max": high or low} if low is not None else None,
            icmp_options={"type": icmp[0], "code": icmp[1]} if icmp else None,
        )

    def flow(source, destination, label, **options):
        rule(source, f"to-{destination}-{label}", "EGRESS", destination, peer_type="NETWORK_SECURITY_GROUP", **options)
        rule(destination, f"from-{source}-{label}", "INGRESS", source, peer_type="NETWORK_SECURITY_GROUP", **options)

    for port in (6443, 12250):
        flow("workers", "api", str(port), low=port)
    flow("workers", "workers", "intra", protocol="all")
    if config.cni == Flannel:
        flow("api", "workers", "control-plane")
    else:
        flow("api", "workers", "kubelet", low=10250)
        flow("api", "workers", "icmp", protocol="1")
        if config.dual_stack:
            flow("api", "workers", "icmpv6", protocol="58")
        for port in (6443, 12250):
            flow("pods", "api", str(port), low=port)
        flow("api", "pods", "control-plane", protocol="all")
        flow("workers", "pods", "traffic", protocol="all")
        flow("pods", "workers", "traffic", protocol="all")
        flow("pods", "pods", "intra", protocol="all")

    for role in ("api", "workers", "pods", "operator"):
        if role in groups:
            rule(role, "osn", "EGRESS", osn_label, low=443 if role in {"api", "operator"} else None,
                 peer_type="SERVICE_CIDR_BLOCK")
    if "pods" in groups:
        rule("pods", "osn-pmtu", "EGRESS", osn_label, protocol="1", icmp=(3, 4), peer_type="SERVICE_CIDR_BLOCK")

    for role in ("api", "workers", "pods"):
        if role not in groups:
            continue
        families = [("4", "0.0.0.0/0", "1", (3, 4))]
        if config.dual_stack:
            families.append(("6", "::/0", "58", (2, 0)))
        for family, cidr, protocol, icmp in families:
            for direction in ("INGRESS", "EGRESS"):
                rule(role, f"pmtu-{family}-{direction.lower()}", direction, cidr, protocol=protocol, icmp=icmp)
    for index, cidr in enumerate(config.api.client_cidrs):
        rule("api", f"client-{index}", "INGRESS", cidr, low=6443)
    for index, cidr in enumerate(config.worker_ssh_cidrs):
        rule("workers", f"ssh-{index}", "INGRESS", cidr, low=22)
    for role, enabled, port in (("workers", config.worker_internet_egress, None),
                                ("pods", config.pod_internet_egress, 443),
                                ("operator", config.operator is not None and config.operator.internet_egress, 443)):
        if enabled:
            rule(role, "internet-v4", "EGRESS", "0.0.0.0/0", low=port)
            if _dual_role(config, role):
                rule(role, "internet-v6", "EGRESS", "::/0", low=port)
    if config.operator:
        flow("operator", "api", "admin", low=6443)
        for index, cidr in enumerate(config.operator.ssh_client_cidrs):
            rule("operator", f"ssh-{index}", "INGRESS", cidr, low=22)
    for role in ("internal_lb", "public_lb"):
        settings = getattr(config, role)
        if settings is None:
            continue
        for key, listener in settings.listeners.items():
            for index, cidr in enumerate(listener.client_cidrs):
                if network_cidr(cidr).version == 6 and not _dual_role(config, role):
                    raise ValueError(f"{role}.listeners.{key}: IPv6 clients require a dual-stack load balancer")
                rule(role, f"listener-{key}-{index}", "INGRESS", cidr,
                     protocol="6" if listener.protocol == "tcp" else "17", low=listener.port)
        flow(role, "workers", "tcp-nodeports", low=30000, high=32767)
        flow(role, "workers", "udp-nodeports", protocol="17", low=30000, high=32767)
        flow(role, "workers", "kube-proxy", low=10256)
    return dict(sorted(groups.items()))
