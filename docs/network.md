# Network module

`Vcn` creates a VCN and its named subnets, route tables, security lists, and gateways. Import `Vcn`, `VcnConfig`, and `SubnetRef` from `oci_modules.network`.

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
