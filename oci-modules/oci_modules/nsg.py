"""Named OCI network security groups and independently managed rules."""

from collections.abc import Mapping, Sequence
from typing import Literal, Self

import pulumi
from pulumi_oci import core
from pydantic import Field, model_validator

from .config import Key, NonEmpty, SecurityRule, Tags


class NsgRule(SecurityRule):
    direction: Literal["INGRESS", "EGRESS"]
    peer: NonEmpty
    peer_type: Literal["CIDR_BLOCK", "SERVICE_CIDR_BLOCK", "NETWORK_SECURITY_GROUP"] = "CIDR_BLOCK"

    @model_validator(mode="after")
    def validate_peer(self) -> Self:
        if self.peer_type == "CIDR_BLOCK":
            self.validate_cidr_family(self.peer)
        return self


class NsgConfig(Tags):
    existing_id: NonEmpty | None = None
    rules: dict[Key, NsgRule] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_ownership(self) -> Self:
        if self.existing_id:
            if not self.existing_id.startswith("ocid1.networksecuritygroup."):
                raise ValueError("existing_id must be an NSG OCID")
            if self.rules or self.defined_tags or self.freeform_tags:
                raise ValueError("rules and tags apply to newly created NSGs")
        return self


def _require_vcn(resource_id, actual, expected, path):
    if actual != expected:
        raise ValueError(f"{path}: {resource_id!r} belongs to VCN {actual!r}, expected {expected!r}")
    return resource_id


def validate_nsg_vcn(nsg_id, vcn_id, path, invoke):
    if isinstance(nsg_id, str) and isinstance(vcn_id, str):
        group = core.get_network_security_group(network_security_group_id=nsg_id, opts=invoke)
        return _require_vcn(nsg_id, group.vcn_id, vcn_id, path)
    group = core.get_network_security_group_output(network_security_group_id=nsg_id, opts=invoke)
    return pulumi.Output.all(nsg_id, group.vcn_id, vcn_id).apply(lambda values: _require_vcn(*values, path))


class NetworkSecurityGroups(pulumi.ComponentResource):
    def __init__(
        self, name: str, groups: Mapping[str, NsgConfig], *, vcn_id: pulumi.Input[str],
        compartment_id: pulumi.Input[str], dependencies: Sequence[pulumi.Resource] = (),
        opts: pulumi.ResourceOptions | None = None,
    ):
        for group_key, group in groups.items():
            for rule_key, rule in group.rules.items():
                if (rule.peer_type == "NETWORK_SECURITY_GROUP" and rule.peer not in groups
                        and not rule.peer.startswith("ocid1.networksecuritygroup.")):
                    raise ValueError(f"nsgs.{group_key}.rules.{rule_key}.peer: unknown NSG {rule.peer!r}")
        super().__init__("oci-modules:network:NetworkSecurityGroups", name, {}, opts)
        child = pulumi.ResourceOptions(parent=self, depends_on=list(dependencies))
        invoke = pulumi.InvokeOptions(parent=self)
        self.ids = {}
        self.rule_resources = []
        for key, group in groups.items():
            if group.existing_id:
                self.ids[key] = validate_nsg_vcn(group.existing_id, vcn_id, f"nsgs.{key}.existing_id", invoke)
            else:
                self.ids[key] = core.NetworkSecurityGroup(
                    f"{name}-{key}", display_name=f"{name}-{key}", compartment_id=compartment_id,
                    vcn_id=vcn_id, defined_tags=group.defined_tags, freeform_tags=group.freeform_tags, opts=child,
                ).id

        for key, group in groups.items():
            for rule_key, rule in group.rules.items():
                peer = rule.peer
                if rule.peer_type == "NETWORK_SECURITY_GROUP":
                    if peer in self.ids:
                        peer = self.ids[peer]
                    else:
                        peer = validate_nsg_vcn(peer, vcn_id, f"nsgs.{key}.rules.{rule_key}.peer", invoke)
                address = (
                    {"source": peer, "source_type": rule.peer_type} if rule.direction == "INGRESS"
                    else {"destination": peer, "destination_type": rule.peer_type}
                )
                options = {}
                if rule.source_ports or rule.destination_ports:
                    protocol_options = "tcp_options" if rule.protocol == "6" else "udp_options"
                    options[protocol_options] = {
                        "source_port_range": rule.source_ports.model_dump() if rule.source_ports else None,
                        "destination_port_range": rule.destination_ports.model_dump() if rule.destination_ports else None,
                    }
                if rule.icmp_options:
                    options["icmp_options"] = rule.icmp_options.model_dump(exclude_none=True)
                self.rule_resources.append(core.NetworkSecurityGroupSecurityRule(
                    f"{name}-{key}/{rule_key}", network_security_group_id=self.ids[key],
                    direction=rule.direction, protocol=rule.protocol, stateless=rule.stateless,
                    description=rule.description, opts=child, **address, **options,
                ))
        self.register_outputs({"ids": self.ids, "rule_ids": [rule.id for rule in self.rule_resources]})
