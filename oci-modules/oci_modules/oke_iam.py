"""IAM statements used by OKE, its operator and the Cluster Autoscaler."""

import pulumi
from pulumi_oci import identity

from .oke_config import OkeConfig, VcnNative


def _scope(compartment_id):
    if compartment_id.startswith("ocid1.tenancy."):
        return "in tenancy"
    return f"in compartment id {compartment_id}"


def _allow(subject, permissions, compartment, condition):
    return [f"Allow {subject} to {permission} {_scope(compartment)} where {condition}"
            for permission in permissions]


def _dynamic_group_subject(reference):
    if reference.startswith("ocid1.dynamicgroup."):
        return f"dynamic-group id {reference}"
    domain, separator, name = reference.partition("/")
    return f"dynamic-group '{domain}'/'{name}'" if separator else f"dynamic-group '{domain}'"


def runtime_statements(config, cluster_id, cluster_compartment, network_compartments, worker_group_id=None):
    cluster_condition = f"request.principal.id = '{cluster_id}'"
    subject = "any-user"
    statements = []
    if config.cni == VcnNative:
        if any(comp != cluster_compartment for comp in network_compartments):
            statements += _allow(subject, ["manage instances"], cluster_compartment, cluster_condition)
        for compartment in network_compartments:
            statements += _allow(subject, ["use private-ips", "use network-security-groups"], compartment,
                                 cluster_condition)
    if config.dual_stack:
        for compartment in network_compartments:
            statements += _allow(subject, ["use ipv6s"], compartment, cluster_condition)
    if config.internal_lb is not None or config.public_lb is not None:
        for compartment in network_compartments:
            statements += _allow(subject, ["use network-security-groups"], compartment, cluster_condition)
            if compartment != cluster_compartment:
                statements += _allow(subject, ["use subnets", "use vnics", "use private-ips"], compartment,
                                     cluster_condition)
    if "ClusterAutoscaler" in config.enabled_addons:
        condition = ("all {request.principal.type = 'workload', request.principal.namespace = 'kube-system', "
                     "request.principal.service_account = 'cluster-autoscaler', "
                     f"request.principal.cluster_id = '{cluster_id}'}}")
        statements += _allow(subject, ["manage cluster-node-pools", "manage instance-family", "use subnets",
                                       "use vnics", "inspect compartments"], cluster_compartment, condition)
        for compartment in network_compartments:
            statements += _allow(subject, ["use subnets", "read virtual-network-family", "use vnics",
                                           "inspect compartments"], compartment, condition)
    if config.iam.self_managed_nodes:
        dynamic_group = (f"dynamic-group id {worker_group_id}" if worker_group_id else
                         _dynamic_group_subject(config.iam.self_managed_nodes.dynamic_group))
        statements += _allow(dynamic_group, ["{CLUSTER_JOIN}"], cluster_compartment,
                             f"target.cluster.id = '{cluster_id}'")
    return sorted(set(statements))


def create_runtime_policy(name, config: OkeConfig, cluster_compartment, statements, opts):
    if config.iam.mode != "managed" or not (
        config.cni == VcnNative or config.dual_stack or config.internal_lb is not None or config.public_lb is not None
        or "ClusterAutoscaler" in config.enabled_addons or config.iam.self_managed_nodes
    ):
        return None
    scope = config.iam.policy_compartment_id or cluster_compartment
    return identity.Policy(
        f"{name}-runtime", name=f"{name}-runtime", compartment_id=scope,
        description="OKE cluster and enabled add-on runtime permissions", statements=statements, opts=opts,
    )


def create_self_managed_node_group(name, config, cluster_id, opts):
    members = ", ".join(
        f"instance.id = '{instance}'" for instance in sorted(config.iam.self_managed_nodes.instance_ids)
    )
    return identity.DynamicGroup(
        f"{name}-self-managed-nodes",
        name=cluster_id.apply(lambda ocid: f"{name}-workers-{ocid[-12:]}"),
        compartment_id=config.iam.tenancy_id,
        description="Instance principals for externally provisioned OKE nodes",
        matching_rule=f"ANY {{{members}}}",
        opts=opts,
    )


def create_operator_iam(name, config, instance_id, cluster_id, cluster_compartment, opts):
    tenancy_id = config.iam.tenancy_id
    if not tenancy_id:
        raise ValueError("iam.tenancy_id: required for a managed operator instance principal")
    group = identity.DynamicGroup(
        f"{name}-operator", name=instance_id.apply(lambda ocid: f"{name}-operator-{ocid[-12:]}"),
        compartment_id=tenancy_id, description="Private OKE operator VM",
        matching_rule=instance_id.apply(lambda ocid: f"instance.id = '{ocid}'"), opts=opts,
    )
    statements = pulumi.Output.all(group.id, cluster_id).apply(lambda ids: _allow(
        f"dynamic-group id {ids[0]}", ["use clusters"], cluster_compartment, f"target.cluster.id = '{ids[1]}'",
    ))
    policy = identity.Policy(
        f"{name}-operator", name=f"{name}-operator", description="Allow the operator VM to use this OKE cluster",
        compartment_id=config.iam.policy_compartment_id or cluster_compartment, statements=statements, opts=opts,
    )
    return {"operator_dynamic_group": group.id, "operator_policy": policy.id}
