# Network module

`Vcn` creates a VCN and its named subnets, route tables, security lists, and gateways. Import `Vcn`, `VcnConfig`, and `SubnetRef` from `oci_modules.network`.

## What gets created

With a compartment and an empty `VcnConfig`, the module creates one IPv4 VCN with `10.50.0.0/16`. Subnets start empty, so the module only creates subnet resources and gateways once the inputs call for them.

| When you configure | Default behavior | What you can change |
| --- | --- | --- |
| A subnet | Private subnet with a generated route table and security list. | Set the CIDR and visibility, append routes or security rules, or attach shared or existing route tables and security lists. |
| Private or public subnets | Private subnets get NAT and Oracle Services Network routes when the corresponding gateways are enabled. Public subnets get an internet gateway route when enabled. | Disable individual gateways, override generated routes, or create or attach a DRG and supply its routes. |
| IPv6 | The VCN uses the selected IPv6 prefix source. Configure IPv6 addresses for each subnet that needs them. | Choose Oracle-assigned, private, or bring-your-own IPv6 prefixes. |

The `Vcn` component manages subnet security lists. `NetworkSecurityGroups` is a separate component for NSGs. See [all configuration inputs](#configuration-inputs) and [examples](../README.md#network-examples).

## Constructor inputs

| Input | Type | Default | Description |
| --- | --- | --- | --- |
| `name` | string | Required | Pulumi logical name and fallback display name. |
| `config` | `VcnConfig` | Required | VCN and subnet configuration. Use `load_config(path).vcn` for a YAML or JSON file with a top-level `vcn` key. |
| `compartment_id` | string | None | Fallback when `config.compartment_id` is unset. An effective compartment OCID is required. |
| `protect` | bool | True | Deletion protection. |
| `opts` | `pulumi.ResourceOptions` | None | Pulumi resource options. |

## Configuration inputs

| Field | Type | Default | Description |
| --- | --- | --- | --- |
| `compartment_id`, `display_name`, `dns_label` | string each | None | OCI compartment, display name, and VCN DNS label. Subnet DNS labels require a VCN DNS label. |
| `cidrs` | list of IPv4 CIDRs | `["10.50.0.0/16"]` | VCN IPv4 address ranges. |
| `ipv6_oracle_gua` | bool | False | Request an Oracle-allocated public IPv6 prefix. |
| `ipv6_private_cidrs` | list of IPv6 CIDRs | Empty | Private IPv6 prefixes for the VCN. |
| `ipv6_byo_prefixes` | list of objects | Empty | Each entry requires `byoipv6range_id` and `ipv6cidr_block`. |
| `gateways.internet.enabled`, `gateways.nat.enabled`, `gateways.service.enabled` | bool each | True | Permit gateway creation when routing calls for it. |
| `gateways.drg` | object | `{mode: disabled}` | Set `mode` to `create` or `attach`. Attach requires `existing_drg_id`. |
| `subnets` | map of subnet objects | Empty | Subnets keyed by logical name. |
| `route_tables` | map of objects | Empty | Shared route tables. Each entry accepts a `rules` list. |
| `security_lists` | map of objects | Empty | Shared security lists. Each entry accepts `ingress` and `egress` rule lists. |
| `defined_tags`, `freeform_tags` | map of strings each | None | OCI resource tags. |

### Subnet, route, and rule inputs

| Field | Type | Default | Description |
| --- | --- | --- | --- |
| `subnets.<key>.cidr` | IPv4 CIDR | Required | Subnet range inside a VCN CIDR. |
| `type` | `private\|public` | `private` | Subnet visibility. |
| `display_name`, `dns_label` | string each | None | OCI subnet naming. |
| `ipv6_cidr`, `ipv6_prefix_index` | IPv6 CIDR, integer 0–255 | None | Select a fixed subnet prefix or an index in the OCI-allocated VCN prefix. |
| `prohibit_internet_ingress` | bool | None | Optional subnet internet ingress setting. |
| `route_table_key`, `route_table_id` | string each | None | Select a shared route table or an existing table OCID. |
| `default_routes`, `route_rules` | bool, list | True, empty | Toggle generated routes and append custom rules to the subnet's generated table. |
| `security_list_keys`, `security_list_ids` | list of strings each | None | Select shared security lists or supply existing list OCIDs. |
| `ingress_rules`, `egress_rules` | list each | Empty | Append rules to the subnet's generated security list. |
| Route rule | object | — | Requires `destination` and `target`. Accepts `destination_type` (default `CIDR_BLOCK`) and `description`. Use `osn` with `SERVICE_CIDR_BLOCK`. Targets accept `internet`, `nat`, `service`, `drg`, or an OCI target OCID. |
| Security rule | object | — | Requires OCI `protocol` and an ingress `source` or egress `destination`. Optional fields are `source_type` or `destination_type` (default `CIDR_BLOCK`), `source_ports` and `destination_ports` (`min`, `max`), `icmp_options` (`type`, optional `code`), `stateless` (default false), and `description`. |

## Outputs

| Attribute | Description |
| --- | --- |
| `vcn_id`, `ipv6_cidrs` | VCN OCID and assigned IPv6 prefixes. |
| `subnets` | Map of `SubnetRef` values with `id`, `cidr`, `type`, `vcn_id`, `compartment_id`, `ipv6_cidrs`, and `prohibit_internet_ingress`. |
| `route_tables` | Maps of route table OCIDs under `shared` and `subnets`, keyed by logical name. |
| `security_lists` | OCIDs under `shared` and lists of attached OCIDs under `subnets`, keyed by logical name. |
| `gateways` | OCIDs for configured gateway keys. |
| `drg_attachment_id` | DRG attachment OCID when configured, otherwise `None`. |

See [Network examples](../examples/network/) for standalone deployments.

## Topology

| Topology | Subnets and routing | Use |
| --- | --- | --- |
| Private VCN | Private subnets with an optional service gateway and NAT gateway. | Private workloads that need Oracle Services Network or outbound internet access. |
| Public and private VCN | Public subnets can route through an internet gateway. Private subnets can use NAT and a service gateway. | Public entry points with private application tiers. |
| Dual-stack VCN | IPv4 plus Oracle-allocated, private, or BYO IPv6 prefixes with per-subnet IPv6 settings. | Workloads that need both address families. See the [OKE dual-stack example](../examples/oke/vcn-native-dual-stack.yaml) for a composed deployment. |

## Gateways and controls

| Capability | Configuration |
| --- | --- |
| Internet, NAT, and service gateways | Enable the gateway under `gateways` and use the corresponding route target. |
| Dynamic Routing Gateway (DRG) | Set `gateways.drg.mode` to `create` or `attach`. Attach mode uses `existing_drg_id`. Define routes for the networks reached through the DRG. |
| Route tables | Use subnet-generated routes, define shared tables, or supply an existing route table OCID. |
| Security lists | Use subnet-generated rules, define shared lists, or attach existing security list OCIDs. |

## Key inputs and outputs

Set the compartment, VCN CIDRs, and named subnets. For each subnet, choose its CIDR, visibility, routes, and security lists. The component returns the VCN ID, subnet references, route and security list IDs, and configured gateway IDs. See the full [inputs](#configuration-inputs) and [outputs](#outputs).

## Compose with other modules

```python
import pulumi
from oci_modules.network import Vcn, VcnConfig

network = Vcn(
    "app-network",
    VcnConfig(subnets={"app": {"cidr": "10.50.1.0/24"}}),
    compartment_id=pulumi.Config().require("compartmentId"),
)
```

Pass `network.subnets` to Compute as `subnet_refs`, or build an `ExistingOkeNetwork` from the VCN ID and the required OKE role subnet IDs. Keep component names and logical keys stable for deployed stacks. [Compute constructor inputs](compute.md#constructor-inputs) · [OKE constructor inputs](oke.md#constructor-inputs)
