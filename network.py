"""
Network module

Creates a VCN + Internet Gateway + Route Table + Security List + one public
Subnet. Equivalent to a small Terraform network module: you instantiate it
with `NetworkArgs` and get back `.vcn_id` / `.subnet_id` to feed into other
modules.
"""

from dataclasses import dataclass
from typing import Optional

import pulumi
import pulumi_oci as oci


@dataclass
class NetworkArgs:
    compartment_id: pulumi.Input[str]
    vcn_cidr: str = "10.0.0.0/16"
    subnet_cidr: str = "10.0.1.0/24"
    vcn_dns_label: str = "corevcn"
    subnet_dns_label: str = "coresub"
    # CIDR allowed to reach SSH (22) on hosts in this subnet.
    allowed_ssh_cidr: str = "0.0.0.0/0"


class Network(pulumi.ComponentResource):
    """A VCN with a single public subnet, ready to host a VM and/or OKE."""

    def __init__(self, name: str, args: NetworkArgs, opts: Optional[pulumi.ResourceOptions] = None):
        super().__init__("oci-infra:network:Network", name, {}, opts)
        child_opts = pulumi.ResourceOptions(parent=self)

        self.vcn = oci.core.Vcn(
            f"{name}-vcn",
            compartment_id=args.compartment_id,
            cidr_blocks=[args.vcn_cidr],
            display_name=f"{name}-vcn",
            dns_label=args.vcn_dns_label,
            opts=child_opts,
        )

        self.internet_gateway = oci.core.InternetGateway(
            f"{name}-igw",
            compartment_id=args.compartment_id,
            vcn_id=self.vcn.id,
            display_name=f"{name}-igw",
            enabled=True,
            opts=child_opts,
        )

        self.route_table = oci.core.RouteTable(
            f"{name}-rt",
            compartment_id=args.compartment_id,
            vcn_id=self.vcn.id,
            route_rules=[
                oci.core.RouteTableRouteRuleArgs(
                    destination="0.0.0.0/0",
                    destination_type="CIDR_BLOCK",
                    network_entity_id=self.internet_gateway.id,
                )
            ],
            opts=child_opts,
        )

        # NOTE: permissive by default (SSH open per allowed_ssh_cidr, all
        # intra-VCN traffic allowed). Tighten allowed_ssh_cidr and/or add
        # narrower rules per-caller before using this for anything real.
        self.security_list = oci.core.SecurityList(
            f"{name}-seclist",
            compartment_id=args.compartment_id,
            vcn_id=self.vcn.id,
            egress_security_rules=[
                oci.core.SecurityListEgressSecurityRuleArgs(
                    destination="0.0.0.0/0",
                    protocol="all",
                )
            ],
            ingress_security_rules=[
                oci.core.SecurityListIngressSecurityRuleArgs(
                    protocol="6",  # TCP
                    source=args.allowed_ssh_cidr,
                    tcp_options=oci.core.SecurityListIngressSecurityRuleTcpOptionsArgs(
                        min=22,
                        max=22,
                    ),
                ),
                oci.core.SecurityListIngressSecurityRuleArgs(
                    protocol="all",
                    source=args.vcn_cidr,
                ),
            ],
            opts=child_opts,
        )

        self.subnet = oci.core.Subnet(
            f"{name}-subnet",
            compartment_id=args.compartment_id,
            vcn_id=self.vcn.id,
            cidr_block=args.subnet_cidr,
            display_name=f"{name}-subnet",
            dns_label=args.subnet_dns_label,
            route_table_id=self.route_table.id,
            security_list_ids=[self.security_list.id],
            opts=child_opts,
        )

        self.vcn_id = self.vcn.id
        self.subnet_id = self.subnet.id

        self.register_outputs({
            "vcn_id": self.vcn.id,
            "subnet_id": self.subnet.id,
        })
