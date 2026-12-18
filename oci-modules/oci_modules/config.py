"""Typed inputs shared by the YAML, JSON, and Python entry points."""

import json
from ipaddress import IPv4Network, IPv6Network, ip_network
from pathlib import Path
from typing import Annotated, Literal, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator


NonEmpty = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Key = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]*$")]
DnsLabel = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z][a-zA-Z0-9]{0,14}$")]
Port = Annotated[int, Field(ge=0, le=65535)]
CidrType = Literal["CIDR_BLOCK", "SERVICE_CIDR_BLOCK"]


class ConfigModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Tags(ConfigModel):
    defined_tags: dict[str, str] | None = None
    freeform_tags: dict[str, str] | None = None


class GatewaySwitch(ConfigModel):
    enabled: bool = True


class DrgConfig(ConfigModel):
    mode: Literal["disabled", "create", "attach"] = "disabled"
    existing_drg_id: NonEmpty | None = None

    @model_validator(mode="after")
    def validate_mode(self) -> Self:
        if self.mode == "attach":
            if not self.existing_drg_id or not self.existing_drg_id.startswith("ocid1.drg."):
                raise ValueError("existing_drg_id must be a DRG OCID in attach mode")
        elif self.existing_drg_id is not None:
            raise ValueError("existing_drg_id is only valid in attach mode")
        return self


class Gateways(ConfigModel):
    internet: GatewaySwitch = Field(default_factory=GatewaySwitch)
    nat: GatewaySwitch = Field(default_factory=GatewaySwitch)
    service: GatewaySwitch = Field(default_factory=GatewaySwitch)
    drg: DrgConfig = Field(default_factory=DrgConfig)


def ipv4_cidr(value: str) -> IPv4Network:
    try:
        if "/" not in value or not value.rsplit("/", 1)[1].isdigit():
            raise ValueError
        return IPv4Network(value)
    except ValueError as error:
        raise ValueError(f"{value!r} must be an IPv4 network CIDR") from error


def network_cidr(value: str) -> IPv4Network | IPv6Network:
    if "/" not in value or not value.rsplit("/", 1)[1].isdigit():
        raise ValueError(f"{value!r} must include a numeric prefix length")
    return ip_network(value)


class RouteRule(ConfigModel):
    destination: NonEmpty
    destination_type: CidrType = "CIDR_BLOCK"
    target: NonEmpty
    description: str | None = None

    @model_validator(mode="after")
    def validate_destination(self) -> Self:
        if self.destination_type == "CIDR_BLOCK":
            network_cidr(self.destination)
        return self


class RouteTableConfig(ConfigModel):
    rules: list[RouteRule] = Field(default_factory=list)


class PortRange(ConfigModel):
    min: Port
    max: Port

    @model_validator(mode="after")
    def validate_order(self) -> Self:
        if self.min > self.max:
            raise ValueError("min must be less than or equal to max")
        return self


class IcmpOptions(ConfigModel):
    type: Annotated[int, Field(ge=0, le=255)]
    code: Annotated[int, Field(ge=0, le=255)] | None = None


class SecurityRule(ConfigModel):
    protocol: NonEmpty
    destination_ports: PortRange | None = None
    source_ports: PortRange | None = None
    icmp_options: IcmpOptions | None = None
    stateless: bool = False
    description: str | None = None

    @model_validator(mode="after")
    def validate_protocol(self) -> Self:
        if self.protocol != "all" and (
            not self.protocol.isascii() or not self.protocol.isdecimal()
            or not 0 <= int(self.protocol) <= 255 or str(int(self.protocol)) != self.protocol
        ):
            raise ValueError("protocol must be 'all' or an IP protocol number as a string")
        if (self.destination_ports or self.source_ports) and self.protocol not in {"6", "17"}:
            raise ValueError("port ranges require TCP ('6') or UDP ('17')")
        if self.icmp_options and self.protocol not in {"1", "58"}:
            raise ValueError("icmp_options require ICMP ('1') or ICMPv6 ('58')")
        return self

    def validate_cidr_family(self, value: str) -> None:
        family = network_cidr(value).version
        if (self.protocol == "1" and family != 4) or (self.protocol == "58" and family != 6):
            raise ValueError(f"ICMP protocol {self.protocol} is incompatible with IPv{family} CIDR")


class IngressRule(SecurityRule):
    source: NonEmpty
    source_type: CidrType = "CIDR_BLOCK"

    @model_validator(mode="after")
    def validate_source(self) -> Self:
        if self.source_type == "CIDR_BLOCK":
            self.validate_cidr_family(self.source)
        return self


class EgressRule(SecurityRule):
    destination: NonEmpty
    destination_type: CidrType = "CIDR_BLOCK"

    @model_validator(mode="after")
    def validate_destination(self) -> Self:
        if self.destination_type == "CIDR_BLOCK":
            self.validate_cidr_family(self.destination)
        return self


class SecurityListConfig(ConfigModel):
    ingress: list[IngressRule] = Field(default_factory=list)
    egress: list[EgressRule] = Field(default_factory=list)


class SubnetConfig(ConfigModel):
    cidr: NonEmpty
    ipv6_cidr: NonEmpty | None = None
    ipv6_prefix_index: int | None = Field(default=None, ge=0, le=255)
    prohibit_internet_ingress: bool | None = None
    type: Literal["private", "public"] = "private"
    display_name: NonEmpty | None = None
    dns_label: DnsLabel | None = None
    route_table_key: Key | None = None
    route_table_id: NonEmpty | None = None
    default_routes: bool = True
    route_rules: list[RouteRule] = Field(default_factory=list)
    security_list_keys: list[Key] | None = None
    security_list_ids: list[NonEmpty] | None = None
    ingress_rules: list[IngressRule] = Field(default_factory=list)
    egress_rules: list[EgressRule] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_associations(self) -> Self:
        ipv4_cidr(self.cidr)
        if self.ipv6_cidr and self.ipv6_prefix_index is not None:
            raise ValueError("choose either ipv6_cidr or ipv6_prefix_index")
        if self.ipv6_cidr and IPv6Network(self.ipv6_cidr).prefixlen != 64:
            raise ValueError("ipv6_cidr must be an IPv6 /64")
        if self.prohibit_internet_ingress is not None and self.prohibit_internet_ingress != (self.type == "private"):
            raise ValueError("prohibit_internet_ingress must agree with the subnet type")
        if self.route_table_key is not None and self.route_table_id is not None:
            raise ValueError("choose either route_table_key or route_table_id")
        if (self.route_table_key or self.route_table_id) and (self.route_rules or not self.default_routes):
            raise ValueError("route_rules and default_routes apply to generated route tables")
        keys, ids = self.security_list_keys or [], self.security_list_ids or []
        if (self.security_list_keys is not None or self.security_list_ids is not None) and not (keys or ids):
            raise ValueError("attach at least one security list, or omit both association fields")
        if (keys or ids) and (self.ingress_rules or self.egress_rules):
            raise ValueError("ingress_rules and egress_rules apply to the generated security list")
        if len(keys) != len(set(keys)) or len(ids) != len(set(ids)):
            raise ValueError("security list associations must be unique")
        return self


class ByoIpv6Prefix(ConfigModel):
    byoipv6range_id: NonEmpty
    ipv6cidr_block: NonEmpty

    @model_validator(mode="after")
    def validate_prefix(self) -> Self:
        if not self.byoipv6range_id.startswith("ocid1.byoiprange."):
            raise ValueError("byoipv6range_id must be a BYOIP range OCID")
        prefix = IPv6Network(self.ipv6cidr_block)
        if not prefix.is_global or prefix.prefixlen > 64:
            raise ValueError("ipv6cidr_block must be a global IPv6 prefix of /64 or larger")
        return self


class VcnConfig(Tags):
    compartment_id: NonEmpty | None = None
    display_name: NonEmpty | None = None
    dns_label: DnsLabel | None = None
    cidrs: list[NonEmpty] = Field(default_factory=lambda: ["10.50.0.0/16"], min_length=1)
    ipv6_oracle_gua: bool = False
    ipv6_private_cidrs: list[NonEmpty] = Field(default_factory=list)
    ipv6_byo_prefixes: list[ByoIpv6Prefix] = Field(default_factory=list)
    gateways: Gateways = Field(default_factory=Gateways)
    subnets: dict[Key, SubnetConfig] = Field(default_factory=dict)
    route_tables: dict[Key, RouteTableConfig] = Field(default_factory=dict)
    security_lists: dict[Key, SecurityListConfig] = Field(default_factory=dict)


class BlockVolumeConfig(ConfigModel):
    size_in_gbs: int = Field(ge=50, le=32768)
    attachment_type: Literal["paravirtualized", "iscsi"] = "paravirtualized"


class PreemptibleConfig(ConfigModel):
    preserve_boot_volume: bool = False


class VmConfig(Tags):
    compartment_id: NonEmpty | None = None
    subnet_key: Key | None = None
    subnet_id: NonEmpty | None = None
    nsg_ids: list[NonEmpty] = Field(default_factory=list)
    assign_public_ip: bool = False
    count: int = Field(default=1, ge=1)
    shape: NonEmpty = "VM.Standard.E6.Flex"
    preemptible: PreemptibleConfig | None = None
    ocpus: float | None = Field(default=None, gt=0)
    memory_in_gbs: float | None = Field(default=None, gt=0)
    operating_system: NonEmpty = "Oracle Linux"
    operating_system_version: NonEmpty = "8"
    availability_domain: NonEmpty | None = None
    boot_volume_size_in_gbs: int | None = Field(default=None, ge=50, le=32768)
    boot_volume_vpus_per_gb: int | None = Field(default=None, ge=10, le=120, multiple_of=10)
    block_volumes: dict[Key, BlockVolumeConfig] = Field(default_factory=dict)
    ssh_public_keys: list[NonEmpty] | None = None
    cloud_init: str | None = None

    @model_validator(mode="after")
    def validate_placement(self) -> Self:
        if (self.subnet_key is None) == (self.subnet_id is None):
            raise ValueError("specify exactly one of subnet_key and subnet_id")
        if self.subnet_id and not self.subnet_id.startswith("ocid1.subnet."):
            raise ValueError("subnet_id must be a subnet OCID")
        return self


class ProjectConfig(ConfigModel):
    vcn: VcnConfig | None = None
    vms: dict[Key, VmConfig] = Field(default_factory=dict)


def _unique_mapping(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate configuration key {key!r}")
        result[key] = value
    return result


class _ConfigLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        self.flatten_mapping(node)
        return _unique_mapping(self.construct_pairs(node, deep=deep))


def read_config(path: str | Path):
    file = Path(path)
    contents = file.read_text(encoding="utf-8")
    if file.suffix.lower() == ".json":
        data = json.loads(contents, object_pairs_hook=_unique_mapping)
    elif file.suffix.lower() in {".yaml", ".yml"}:
        data = yaml.load(contents, Loader=_ConfigLoader)
    else:
        raise ValueError(f"{file}: expected .json, .yaml, or .yml")
    return data


def load_config(path: str | Path) -> ProjectConfig:
    return ProjectConfig.model_validate(read_config(path))
