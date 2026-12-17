# Pulumi OCI VCN and VM module requirements

Build two reusable Pulumi Python components from the working [network](network.py) and [VM](vm.py) code. Use the existing [E6 launch example](e6_vm_args.py) as the compute baseline. Deploy through a new Pulumi stack with independent state. The existing stack and its resources stay under their current ownership until the owner deletes them.

## Module interface

- Expose one callable Python entry point per module. Each takes a stable logical name and a typed configuration object. The caller can load that object from YAML or JSON using the same field names, types, validation, and defaults in either format.
- A VCN call manages one VCN with zero or more named subnets. A VM call manages one or more named VM definitions, each of which can create multiple identical instances. Call either module independently and call it multiple times in a stack.
- Use named maps for subnets, route tables, security lists, and VM definitions. Use lists for CIDRs, ingress and egress rules, route rules, and SSH public keys. Key resource identities by logical name and, for VM replicas, by a stable replica number. Reordering definitions must preserve resource identities.
- Apply defaults to omitted fields. Preserve explicit `false` values and empty collections. Inherit shared values such as the compartment OCID from stack configuration when supplied there. Report required values with no default, invalid fields, and unresolved references with the affected configuration path during preview whenever values are available.
- Return named Pulumi outputs that other components can consume directly. When composing modules in the same stack, pass subnet outputs as Pulumi inputs so deployment order follows the resource dependency.

The [OKE v1 requirements](oci-modules/oke/requirements.md) extend the base modules with the IPv6 and NSG capabilities described below. Existing IPv4 callers keep their current defaults and resource identities when they omit the new settings.

## Module 1 — VCN and subnets

### Inputs and associations

| Input | Requirement or default |
| --- | --- |
| Compartment and region | Use the selected OCI provider region. Require a compartment OCID from the module input or stack configuration. |
| VCN CIDRs | Default to `["10.50.0.0/16"]`. Accept one or more IPv4 CIDRs. |
| Subnets | Each entry requires a unique key and an explicit IPv4 CIDR. Default to a private regional subnet. Allow public subnets and optional display name and DNS label overrides. |
| Route tables | Allow named tables with lists of route rules. Each subnet can use its generated table, reference a named table, or use an existing route table OCID in the VCN. |
| Security lists | Allow named lists with separate ingress and egress rule arrays. Each subnet can use its generated security list, or explicitly attach one or more named lists or existing security list OCIDs in the VCN. |
| Tags and naming | Allow VCN display name, DNS label, and defined and free-form tag overrides. Derive default resource names from stable logical keys. |

Validate VCN and subnet CIDRs for valid syntax, containment, and overlap. Configure private subnets to prohibit public IP assignment. When a subnet references a shared route table or security list, the referenced resource supplies the policy for that association.

Use the first eight characters of the subnet display name, or its logical key when no display name is supplied, as the prefix for generated resource display names. Append `-rt` for the route table and `-sl` for the security list. Keep the full subnet key in Pulumi resource identities so display-name changes are in-place updates. Shared and existing resources keep their own names.

### Gateways and routing

Gateway creation flags are VCN-level inputs. Each enabled gateway is shared by the subnets that use it. Subnets use gateways through their associated route tables.

| Input | Default and behavior |
| --- | --- |
| `gateways.internet.enabled` | Defaults to `true`. Create an Internet Gateway only when the flag is enabled and at least one public subnet is defined. Generated public route tables then include `0.0.0.0/0` via the Internet Gateway. |
| `gateways.nat.enabled` | Defaults to `true`. Create a NAT Gateway when enabled and at least one private subnet is defined. Generated private route tables then include `0.0.0.0/0` via NAT. |
| `gateways.service.enabled` | Defaults to `true`. Create a Service Gateway when enabled and at least one private subnet is defined. Generated private route tables then route the regional Oracle Services Network (OSN) service CIDR label through the Service Gateway. Resolve the label from OCI for the selected region. |
| `gateways.drg.mode` | Defaults to `disabled`. `create` creates a DRG and attaches the VCN. `attach` requires an existing DRG OCID and attaches the VCN to it. DRG subnet routes require explicit destination CIDRs and a DRG target in the route rules. An attachment with an empty DRG route list adds zero subnet routes to the DRG. |

- A route rule includes the destination, destination type, target, and optional description. Targets may be a supported gateway key or an existing OCI route target OCID. Validate target availability and reject duplicate or incompatible destinations and gateway combinations.
- Allow callers to add route-rule lists to generated tables and explicitly disable generated routes for any subnet table that needs a fully custom policy. Caller-defined shared tables use their declared rules. Reject module-defined private subnet routes that send traffic directly to an Internet Gateway.

### Default security lists

- Use stateful rules by default. Allow ICMP echo traffic within the same subnet using that subnet’s CIDR. Require explicit ingress rules for SSH, application ports, and traffic from other subnets.
- Allow stateful TCP egress to destination port `22` within the subnet CIDR in each generated security list. Caller-defined security lists supply their own rules.
- On private subnets using the Service Gateway, allow outbound HTTPS to the regional OSN service CIDR label. Other outbound traffic requires an explicit egress rule. A NAT route provides a path for permitted traffic and its security list still controls which destinations and ports are allowed.
- Support caller-defined ingress and egress rules with protocol, source or destination and its type, applicable TCP or UDP port ranges or ICMP type and code, statefulness, and optional descriptions. Attach an explicit security list so subnet creation does not inherit the OCI default security list by omission.

### Outputs

Return the VCN OCID, a map of subnets keyed by logical name with subnet OCID, CIDR, and public/private status, and maps of route table, security list, and gateway OCIDs. Include the DRG attachment OCID when created.

### IPv6 support for OKE v1

- Keep IPv4 enabled by default. Add optional IPv6 for a managed VCN and per-subnet IPv6 prefix selection, alongside the existing IPv4 CIDRs. Support OCI-allocated GUA prefixes and caller-supplied OCI-supported IPv6 prefixes, including ULA. Allow IPv4-only and dual-stack subnets in one VCN. Validate CIDR syntax, approved prefix lengths, containment and overlap. Where assignments depend on OCI outputs, validate before creating dependent resources once prefixes resolve.
- Support IPv6 destinations in route tables, family-appropriate gateway targets and ICMPv6 security rules. Preserve existing IPv4 gateway defaults. Support public IPv6 internet routes when explicitly requested and IPv6 prefixes support that route. Reject an IPv6 route to a NAT Gateway. Keep IPv6 internet routing explicit and represent public-IP and internet-ingress settings independently wherever the OCI API exposes distinct controls.
- Expose the VCN IPv6 prefixes and subnet IPv4 and IPv6 CIDRs, compartment, regional or availability-domain placement, and OCI visibility flags. Provide equivalent metadata for caller-supplied subnet and VCN IDs so OKE can validate placement without taking ownership. The OKE component applies its service-specific subnet rules.

### Network security groups for OKE v1

- Provide a reusable Network component that takes a VCN OCID or Pulumi output, a compartment and a named NSG map. A group entry can create an NSG with explicitly provided rules or reference an existing same-VCN NSG by OCID. Support creating and referencing groups in the same call, including in a VCN created outside the stack. In existing-VCN mode, manage only new NSGs and their rules.
- Accept named ingress and egress rules with stable keys, protocol, IPv4 or IPv6 CIDR, supported OCI service CIDR, or same-VCN NSG peer by key or OCID. Support source and destination port ranges, ICMP/ICMPv6 options, statefulness and descriptions. Validate protocol and address compatibility and reject cross-VCN peers, unresolved keys and a rule definition for a caller-owned NSG. Resolve all group IDs before creating rules so peer references work in either direction.
- Return a role-independent map of NSG OCIDs by key and make rule readiness available to consumers. Consumers attach NSGs to their supported OCI resources. Security lists continue to attach to subnets and contribute their own allow rules. The Network component supplies generic primitives, and OKE supplies its role-specific rules. [OCI NSGs](https://docs.oracle.com/en-us/iaas/Content/Network/Concepts/networksecuritygroups.htm)

## Module 2 — Compute VMs

| Input | Requirement or default |
| --- | --- |
| VM definitions | Each named entry describes a VM or a group of replicas. `count` defaults to `1`. Generate distinct names and stable identities within each group. Changing the count preserves the instances at retained replica numbers. |
| Subnet placement | Require a subnet key from a supplied VCN module output or an external subnet OCID. For external subnets, read their public-IP policy from OCI. |
| NSG attachment for OKE v1 | Accept optional NSG OCIDs or Pulumi outputs for the primary VNIC, including managed NSG outputs for the operator VM. Validate that the subnet and each selected NSG share the same VCN. Omitted NSGs preserve the existing VM behavior. |
| Public IP | `assign_public_ip` defaults to `false`, including on public subnets. Accept `true` only on a subnet that permits public IPs. Reject the request on a private subnet. |
| Compute shape | Default to `VM.Standard.E6.Flex` with `1` OCPU and `16` GB of memory. Allow shape, OCPU, and memory overrides. Validate Flex sizing and use the shape's own sizing for fixed shapes. |
| OS and image | Default to Oracle Linux 8. Allow overrides for OS type and version. Select the newest matching platform image available in the region and compatible with the chosen shape. If there is no match, report the requested OS, version, and shape. Image OCIDs are resolved by the module. |
| Availability domain | Allow an explicit availability domain. For an availability-domain-specific subnet, inherit that placement when omitted and reject a conflicting value. Otherwise, choose a compatible availability domain when omitted. |
| Boot volume | Allow size in GB and performance in VPUs per GB. Use OCI image and boot-volume defaults for omitted values. |
| Data block volumes | Accept an optional `block_volumes` map of named volumes. Each volume requires `size_in_gbs` and defaults to `attachment_type: paravirtualized`. Allow `iscsi` as an alternative. Omit the map or use an empty map to create no data volumes. |
| Access and metadata | Require one or more SSH public keys for Linux unless supplied as shared configuration. Allow optional cloud-init user data and defined and free-form tags. |
| Compartment | Use the module’s or stack’s compartment OCID by default. Allow an explicit per-VM override. |

Create one data volume per named entry per replica in that replica’s availability domain and compartment. Manage the volume and attachment as separate Pulumi resources so adding a data volume preserves the instance and boot volume. Apply the VM component’s deletion protection to both resources. Guest filesystem formatting and mounting are outside the module’s scope.

Return a map keyed by VM definition and replica with instance OCID, subnet OCID, private IP, and public IP when assigned. If data volumes are configured, return their volume and attachment OCIDs by volume key under each replica.

## Example combined input

The stack supplies its compartment and Linux SSH public keys. The private application subnet gets NAT and OSN routes. The public edge subnet gets an Internet Gateway route. The app group launches two private VMs, and the edge VM explicitly requests a public IP. A separate ingress rule is needed to reach it from the internet.

```yaml
vcn:
  subnets:
    app:
      cidr: 10.50.1.0/24
    edge:
      cidr: 10.50.2.0/24
      type: public
vms:
  app:
    subnet_key: app
    count: 2
  edge:
    subnet_key: edge
    assign_public_ip: true
```

An independent VM call can use a subnet from another stack or module by supplying its OCID. The same schema is available in JSON.

```json
{
  "vms": {
    "worker": {
      "subnet_id": "ocid1.subnet.oc1..example",
      "count": 2
    }
  }
}
```

## Acceptance criteria

1. Equivalent YAML and JSON inputs produce the same Pulumi preview. An omitted optional field takes its default, and an explicit `false` disables the corresponding behavior.
2. A mixed VCN creates both subnet types with the expected route tables, security lists, and gateway routes. A private-only VCN creates no Internet Gateway. A public-only VCN creates neither a NAT Gateway nor a Service Gateway. Disabling a gateway omits its generated routes.
3. Generated route tables and security lists use the eight-character subnet name prefix and retain their Pulumi identities. Generated lists allow same-subnet ICMP echo and TCP `22` egress. Private defaults also allow HTTPS egress to OSN when the Service Gateway is enabled. SSH ingress and general internet egress require explicit rules. Caller-defined route tables and security lists can be shared across subnets.
4. Both DRG modes can attach a VCN. No route to the DRG appears until a caller supplies a DRG route rule. Invalid subnet CIDRs, gateway combinations, and unknown references produce actionable validation errors.
5. VMs deploy using either a VCN subnet output or an existing subnet OCID. A VM on a public subnet has a private IP only by default, an explicit request can add a public IP there, and a private subnet rejects the same request.
6. An instance group grows or shrinks without renaming retained replicas, and reordering input definitions preserves resource identities. A missing compatible image produces an actionable error.
7. The modules preview in a new stack without importing or modifying resources from the existing stack.
8. Adding a data block volume to an existing VM previews a volume and attachment creation while preserving the VM identity. Replicas receive separate volumes, and an omitted attachment type uses `paravirtualized`.
9. A managed VCN supports IPv4-only and dual-stack subnets together. The modules expose both CIDR families, accept valid IPv6 routes and ICMPv6 rules, and reject overlapping prefixes or IPv6 NAT routes. Existing IPv4-only inputs preserve their current behavior.
10. Create NSGs and peer rules in a newly managed VCN and in an existing VCN while referencing a caller-owned group. Reject a cross-VCN peer or VM attachment. Confirm that deleting module-managed NSGs leaves the existing VCN, subnets, security lists and caller-owned NSGs in place.

## References

- [Oracle Terraform VCN module and examples](https://github.com/oracle-terraform-modules/terraform-oci-vcn/tree/main)
- [OCI Service Gateway and service CIDR labels](https://docs.oracle.com/en-us/iaas/Content/Network/Tasks/servicegateway.htm)
- [OCI security rules](https://docs.oracle.com/en-us/iaas/Content/Network/Concepts/securityrules.htm)
- [OCI compute shapes](https://docs.oracle.com/en-us/iaas/Content/Compute/References/computeshapes.htm)
