"""OCI Kubernetes Engine cluster, managed node pools and supporting resources."""

import re
from base64 import b64encode
from dataclasses import dataclass
from math import ceil

import pulumi
from pulumi_oci import containerengine as ce, core, identity

from .compute import VmGroup, _shape_config
from .config import VmConfig, ipv4_cidr
from .network import Vcn
from .nsg import NetworkSecurityGroups
from .oke_config import Flannel, OkeConfig, VcnNative
from .oke_iam import create_operator_iam, create_runtime_policy, create_self_managed_node_group, runtime_statements
from .oke_network import ExistingOkeNetwork, SubnetDetails, inspect_existing, managed_vcn_config, oke_nsgs

_IMAGE_BUILD = re.compile(r"-OKE-(\d+\.\d+\.\d+)-(\d+)(?:$|-)", re.IGNORECASE)


@dataclass(frozen=True)
class PoolPlan:
    domains: list[str]
    image_id: str
    shape_config: ce.NodePoolNodeShapeConfigArgs | None
    max_pods: int


def _image_build(source_name, version):
    match = _IMAGE_BUILD.search(source_name or "")
    if match and match.group(1) == version.removeprefix("v"):
        return int(match.group(2))
    return None


def _check_addons(config, invoke):
    for name, addon in config.enabled_addons.items():
        catalog = ce.get_addon_options(addon_name=name, kubernetes_version=config.kubernetes_version,
                                       should_show_all_versions=addon.version is not None, opts=invoke)
        options = [option for option in catalog.addon_options or [] if option.name == name]
        active = [version for option in options for version in option.versions if version.status.upper() == "ACTIVE"]
        if not active or (addon.version and all(version.version_number != addon.version for version in active)):
            raise ValueError(f"addons.{name}: unavailable version for {config.kubernetes_version} in this region")
        keys = set(addon.configurations)
        if addon.version:
            active = [version for version in active if version.version_number == addon.version]
        if keys and not any(keys <= {item.key for item in version.configurations or []} for version in active):
            raise ValueError(f"addons.{name}.configurations: keys are not supported by an available add-on version")


def _pool_plans(config, details, compartment, invoke):
    domains = sorted(item.name for item in identity.get_availability_domains(
        compartment_id=compartment, opts=invoke,
    ).availability_domains)
    catalog = ce.get_node_pool_option(
        node_pool_option_id="all", compartment_id=compartment, node_pool_k8s_version=config.kubernetes_version,
        should_list_all_patch_versions=True, opts=invoke,
    )
    image_builds = {}
    for image in catalog.sources or []:
        build = _image_build(image.source_name, config.kubernetes_version)
        if image.image_id and build is not None:
            image_builds[image.image_id] = build
    image_ids = sorted(image_builds, key=lambda image_id: (-image_builds[image_id], image_id))
    shape_cache = {}

    def available(shape_name, domain, image_id):
        key = (shape_name, domain, image_id)
        if key not in shape_cache:
            shapes = core.get_shapes(compartment_id=compartment, availability_domain=domain,
                                     image_id=image_id, shape=shape_name, opts=invoke).shapes
            shape_cache[key] = next((shape for shape in shapes if shape.name == shape_name), None)
        return shape_cache[key]

    plans = {}
    worker_demand = {}
    pod_demand = 0
    for key, pool in config.node_pools.items():
        path = f"node_pools.{key}"
        subnet = details[pool.worker_subnet]
        if pool.availability_domains:
            candidates = pool.availability_domains
        elif subnet.availability_domain:
            candidates = [subnet.availability_domain]
        else:
            candidates = domains
        if not candidates or set(candidates) - set(domains):
            raise ValueError(f"{path}.availability_domains: invalid for the selected OCI region")
        if subnet.availability_domain and candidates != [subnet.availability_domain]:
            raise ValueError(f"{path}.availability_domains: worker subnet is in {subnet.availability_domain}")
        image_candidates = [pool.image_id] if pool.image_id else image_ids
        for image_id in image_candidates:
            build = image_builds.get(image_id)
            if pool.image_id and build is None:
                image = core.get_image(image_id=image_id, opts=invoke)
                build = _image_build(image.display_name, config.kubernetes_version)
            if build is None or (config.dual_stack and build < 754):
                continue
            by_domain = {domain: available(pool.shape, domain, image_id) for domain in candidates}
            eligible = [domain for domain in candidates if by_domain[domain] is not None]
            if not eligible or (pool.availability_domains and eligible != candidates):
                continue
            # Use one eligible domain by default. Explicit placement can span regional subnets.
            if not pool.availability_domains:
                eligible = eligible[:1]
            chosen = by_domain[eligible[0]]
            sizing = _shape_config(pool, chosen, path)
            if sizing:
                for domain in eligible[1:]:
                    _shape_config(pool.model_copy(update={"ocpus": sizing.ocpus,
                                                         "memory_in_gbs": sizing.memory_in_gbs}),
                                  by_domain[domain], path)
            node_shape_config = ce.NodePoolNodeShapeConfigArgs(
                ocpus=sizing.ocpus, memory_in_gbs=sizing.memory_in_gbs,
            ) if sizing else None
            max_pods = 0
            if config.cni == VcnNative:
                max_vnics = min(_max_vnics(by_domain[domain], sizing) for domain in eligible)
                shape_limit = min(256, (max_vnics - 1) * 31)
                if shape_limit < 1 or (pool.max_pods_per_node and pool.max_pods_per_node > shape_limit):
                    raise ValueError(f"{path}.max_pods_per_node: {pool.shape} supports up to {max(0, shape_limit)} pods")
                max_pods = pool.max_pods_per_node or min(31, shape_limit)
            plans[key] = PoolPlan(eligible, image_id, node_shape_config, max_pods)
            break
        if key not in plans:
            version = config.kubernetes_version
            raise ValueError(f"{path}.image_id: no OKE image for {version} and {pool.shape} in the selected domains"
                             + (" with build 754 or later" if config.dual_stack else ""))

        limit = pool.autoscale.max_size if pool.autoscale is not None else pool.size
        _, demand = worker_demand.get(subnet.cidr, (pool.worker_subnet, 0))
        worker_demand[subnet.cidr] = (pool.worker_subnet, demand + limit)
        if config.cni == VcnNative:
            pod_demand += 32 * ceil(plans[key].max_pods / 31) * limit
    if config.cni == VcnNative:
        pod_cidr = details["pods"].cidr
        _, node_demand = worker_demand.pop(pod_cidr, ("pods", 0))
        _require_usable_ips(pod_cidr, pod_demand + node_demand, "pods")
    for cidr, (key, demand) in worker_demand.items():
        _require_usable_ips(cidr, demand, key)
    return plans


def _max_vnics(shape, sizing):
    # Flexible shapes may expose a multiplier and static floor/ceiling.
    options = getattr(shape, "max_vnic_attachment_options", None) or []
    if sizing and options:
        option = options[0]
        multiplier = getattr(option, "default_per_ocpu", None)
        if multiplier:
            limit = int(multiplier * sizing.ocpus)
            return int(min(option.max or limit, max(option.min or 1, limit)))
    return int(shape.max_vnic_attachments or 1)


def _require_usable_ips(cidr, required, key):
    usable = ipv4_cidr(cidr).num_addresses - 3
    if required > usable:
        raise ValueError(f"network.subnets.{key}: {cidr} has {usable} usable IPv4 addresses but needs {required}")


def _check_policy_scope(config, cluster_compartment, network_compartments):
    if config.iam.mode != "managed" or config.iam.policy_compartment_id:
        return
    cross_compartment = set(network_compartments) - {cluster_compartment}
    needs_network_policy = (config.cni == VcnNative or config.internal_lb is not None or config.public_lb is not None
                            or "ClusterAutoscaler" in config.enabled_addons)
    if cross_compartment and needs_network_policy:
        raise ValueError("iam.policy_compartment_id: specify a policy scope that covers the cluster and network compartments")


def _node_cloud_init(pool, path):
    if pool.cloud_init_path is not None:
        raise ValueError(f"{path}.cloud_init_path: use load_oke_config or provide inline cloud_init in Python")
    if pool.cloud_init is None:
        return None
    if "/opc/v2/instance/metadata/oke_init_script" not in pool.cloud_init:
        raise ValueError(f"{path}.cloud_init: retain Oracle's default OKE bootstrap from the instance metadata service")
    return {"user_data": pulumi.Output.secret(b64encode(pool.cloud_init.encode("utf-8")).decode("ascii"))}


def _node_pool_options(config, pool, info, subnet_ids, nsg_ids):
    pod_network = None
    if config.cni == VcnNative:
        pod_network = ce.NodePoolNodeConfigDetailsNodePoolPodNetworkOptionDetailsArgs(
            cni_type=config.cni, max_pods_per_node=info.max_pods,
            pod_subnet_ids=[subnet_ids["pods"]], pod_nsg_ids=[nsg_ids["pods"]],
        )
    preemptible = None
    if pool.preemptible is not None:
        action = ce.NodePoolNodeConfigDetailsPlacementConfigPreemptibleNodeConfigPreemptionActionArgs(
            type="TERMINATE", is_preserve_boot_volume=pool.preemptible.preserve_boot_volume,
        )
        preemptible = ce.NodePoolNodeConfigDetailsPlacementConfigPreemptibleNodeConfigArgs(preemption_action=action)
    return ce.NodePoolNodeConfigDetailsArgs(
        placement_configs=[ce.NodePoolNodeConfigDetailsPlacementConfigArgs(
            availability_domain=domain, subnet_id=subnet_ids[pool.worker_subnet],
            preemptible_node_config=preemptible,
        ) for domain in info.domains],
        size=pool.size, nsg_ids=[nsg_ids["workers"]], node_pool_pod_network_option_details=pod_network,
        defined_tags=pool.defined_tags if pool.defined_tags is not None else config.defined_tags,
        freeform_tags=pool.freeform_tags if pool.freeform_tags is not None else config.freeform_tags,
    )


def _addon_args(name, addon, config, pool_ids):
    settings = dict(addon.configurations)
    if name == "ClusterAutoscaler":
        autoscaled = {key: pool.autoscale for key, pool in config.node_pools.items() if pool.autoscale}

        def pool_specs(ids):
            return ",".join(f"{autoscaled[key].min_size}:{autoscaled[key].max_size}:{pool_id}"
                            for key, pool_id in sorted(ids.items()))

        settings.update(authType="workload", nodes=pulumi.Output.from_input(
            {key: pool_ids[key] for key in autoscaled},
        ).apply(pool_specs))
    return [ce.AddonConfigurationArgs(key=key, value=value) for key, value in sorted(settings.items())]


class Oke(pulumi.ComponentResource):
    """Create an OKE cluster from a managed or caller-owned VCN."""

    def __init__(
        self, name: str, config: OkeConfig, *, compartment_id: str | None = None,
        existing_network: ExistingOkeNetwork | None = None, ssh_public_keys=(), protect: bool = True,
        opts: pulumi.ResourceOptions | None = None,
    ):
        cluster_compartment = config.cluster_compartment_id or compartment_id
        if not cluster_compartment or not cluster_compartment.startswith(("ocid1.compartment.", "ocid1.tenancy.")):
            raise ValueError("cluster_compartment_id: set a valid OCI compartment or tenancy OCID here or in the "
                             "Pulumi stack's compartmentId setting")
        network_compartment = config.network_compartment_id or (
            config.network.vcn.compartment_id if config.network.vcn else None
        ) or compartment_id or cluster_compartment
        if existing_network is not None and (config.network.mode != "existing" or config.network.vcn_id
                                             or config.network.subnet_ids):
            raise ValueError("existing_network requires mode: existing and no VCN or subnet OCIDs in config")
        if config.operator and config.operator.instance_principal and config.iam.mode == "managed" and not config.iam.tenancy_id:
            raise ValueError("iam.tenancy_id is required for a managed operator instance principal")
        cloud_init = {key: _node_cloud_init(pool, f"node_pools.{key}") for key, pool in config.node_pools.items()}

        super().__init__("oci-modules:containerengine:Oke", name, {}, pulumi.ResourceOptions.merge(
            pulumi.ResourceOptions(protect=protect), opts,
        ))
        child = pulumi.ResourceOptions(parent=self)
        invoke = pulumi.InvokeOptions(parent=self)
        versions = ce.get_cluster_option(cluster_option_id="all", compartment_id=cluster_compartment,
                                         should_list_all_patch_versions=True, opts=invoke).kubernetes_versions
        if not versions:
            raise ValueError("kubernetes_version: OCI returned no OKE versions for the configured compartment and "
                             "region. Verify the OCI region, compartment OCID, and provider permissions.")
        if config.kubernetes_version not in versions:
            raise ValueError(f"kubernetes_version: {config.kubernetes_version} is unavailable in the selected region")
        _check_addons(config, invoke)
        osn = next((service.cidr_block for service in core.get_services(opts=invoke).services
                    if service.name.startswith("All ") and "Oracle Services Network" in service.name), None)
        if not osn:
            raise ValueError("Could not resolve the regional all-services OSN CIDR label")
        nsg_config = oke_nsgs(config, osn)

        network = None
        if config.network.mode == "create":
            vcn_settings = managed_vcn_config(config, network_compartment)
            details = {key: SubnetDetails(subnet.cidr, [], subnet.type == "public", network_compartment)
                       for key, subnet in vcn_settings.subnets.items()}
            plans = _pool_plans(config, details, cluster_compartment, invoke)
            network_compartments = [network_compartment]
            _check_policy_scope(config, cluster_compartment, network_compartments)
            network = Vcn(f"{name}-network", vcn_settings, protect=protect, opts=child)
            self.vcn_id = network.vcn_id
            self.subnet_ids = {key: network.subnets[key].id for key in config.subnet_roles}
            api_subnet_id = self.subnet_ids["api"]
        else:
            reference = existing_network or ExistingOkeNetwork(config.network.vcn_id, config.network.subnet_ids)
            if not reference.vcn_id:
                raise ValueError("network.vcn_id: expected a VCN OCID or an ExistingOkeNetwork reference")
            missing = config.subnet_roles.keys() - reference.subnet_ids.keys()
            if missing:
                raise ValueError(f"network.subnet_ids: missing roles {', '.join(sorted(missing))}")
            unexpected = reference.subnet_ids.keys() - config.subnet_roles.keys()
            if unexpected:
                raise ValueError(f"network.subnet_ids: roles not enabled: {', '.join(sorted(unexpected))}")
            self.vcn_id = reference.vcn_id
            self.subnet_ids = dict(reference.subnet_ids)

            def inspect_inputs(values):
                vcn_id, subnet_ids = values
                result = inspect_existing(config, vcn_id, subnet_ids, invoke, config.network_compartment_id)
                result["compartments"] = sorted({result["vcn_compartment"], *(
                    subnet.compartment for subnet in result["subnets"].values()
                )})
                _check_policy_scope(config, cluster_compartment, result["compartments"])
                result["plans"] = _pool_plans(config, result["subnets"], cluster_compartment, invoke)
                return result

            if isinstance(self.vcn_id, str) and all(isinstance(value, str) for value in self.subnet_ids.values()):
                inspection = inspect_inputs((self.vcn_id, self.subnet_ids))
                plans = inspection["plans"]
                nsg_compartment = inspection["vcn_compartment"]
                network_compartments = inspection["compartments"]
                api_subnet_id = self.subnet_ids["api"]
            else:
                inspection = pulumi.Output.all(self.vcn_id, self.subnet_ids).apply(inspect_inputs)
                plans = inspection["plans"]
                nsg_compartment = inspection["vcn_compartment"]
                network_compartments = inspection["compartments"]
                api_subnet_id = inspection.apply(lambda _: reference.subnet_ids["api"])
            network_compartment = nsg_compartment

        groups = NetworkSecurityGroups(
            f"{name}-nsg", nsg_config, vcn_id=self.vcn_id,
            compartment_id=network_compartment, opts=child,
        )
        self.nsg_ids = groups.ids
        load_balancer_role = "public_lb" if config.dual_stack else (
            "internal_lb" if config.internal_lb is not None else "public_lb"
        )
        default_load_balancer = self.subnet_ids.get(load_balancer_role)
        k8s_network = None
        if config.cni == Flannel or config.services_cidr:
            k8s_network = ce.ClusterOptionsKubernetesNetworkConfigArgs(
                pods_cidr=(config.flannel_pods_cidr or "10.244.0.0/16") if config.cni == Flannel else None,
                services_cidr=config.services_cidr,
            )
        self.cluster = ce.Cluster(
            f"{name}-cluster", name=config.cluster_name or name, compartment_id=cluster_compartment,
            kubernetes_version=config.kubernetes_version, type=config.cluster_type, vcn_id=self.vcn_id,
            cluster_pod_network_options=[ce.ClusterClusterPodNetworkOptionArgs(cni_type=config.cni)],
            endpoint_config=ce.ClusterEndpointConfigArgs(
                subnet_id=api_subnet_id, is_public_ip_enabled=config.api.public, nsg_ids=[self.nsg_ids["api"]],
            ),
            options=ce.ClusterOptionsArgs(
                ip_families=config.ip_families, kubernetes_network_config=k8s_network,
                service_lb_subnet_ids=[default_load_balancer] if default_load_balancer is not None else None,
            ),
            defined_tags=config.defined_tags, freeform_tags=config.freeform_tags,
            opts=pulumi.ResourceOptions(parent=self, depends_on=groups.rule_resources),
        )
        self.cluster_id = self.cluster.id
        self.endpoints = self.cluster.endpoints.apply(lambda endpoints: {
            "private": endpoints[0].private_endpoint if endpoints else None,
            "public": endpoints[0].public_endpoint if endpoints else None,
            "ipv6": endpoints[0].ipv6endpoint if endpoints else None,
        })
        self.kubernetes_version = self.cluster.kubernetes_version
        self.iam = {}
        worker_group_id = None
        worker_iam = config.iam.self_managed_nodes
        if worker_iam and worker_iam.instance_ids:
            group = create_self_managed_node_group(name, config, self.cluster.id, child)
            worker_group_id = group.id
            self.iam["self_managed_worker_dynamic_group"] = worker_group_id
        self.iam_statements = pulumi.Output.all(self.cluster.id, network_compartments, worker_group_id).apply(
            lambda values: runtime_statements(config, values[0], cluster_compartment, set(values[1]), values[2]),
        )
        policy = create_runtime_policy(name, config, cluster_compartment, self.iam_statements, child)
        if policy:
            self.iam["runtime_policy"] = policy.id

        self.node_pools = {}
        pool_dependencies = [policy] if policy else []
        for key, pool in config.node_pools.items():
            plan = plans[key]
            if isinstance(plan, pulumi.Output):
                node_config = plan.apply(lambda info, entry=pool: _node_pool_options(
                    config, entry, info, self.subnet_ids, self.nsg_ids,
                ))
                image_id = plan.image_id
                shape_config = plan.shape_config
            else:
                node_config = _node_pool_options(config, pool, plan, self.subnet_ids, self.nsg_ids)
                image_id, shape_config = plan.image_id, plan.shape_config
            self.node_pools[key] = ce.NodePool(
                f"{name}-pool-{key}", name=f"{name}-{key}", cluster_id=self.cluster.id,
                compartment_id=cluster_compartment, node_shape=pool.shape, node_shape_config=shape_config,
                kubernetes_version=config.kubernetes_version, node_config_details=node_config,
                node_source_details=ce.NodePoolNodeSourceDetailsArgs(
                    source_type="IMAGE", image_id=image_id,
                    boot_volume_size_in_gbs=str(pool.boot_volume_size_in_gbs) if pool.boot_volume_size_in_gbs else None,
                ),
                node_metadata=cloud_init[key],
                ssh_public_key="\n".join(pool.ssh_public_keys or ssh_public_keys) or None,
                initial_node_labels=[ce.NodePoolInitialNodeLabelArgs(key=label, value=value)
                                     for label, value in sorted(pool.labels.items())],
                defined_tags=pool.defined_tags if pool.defined_tags is not None else config.defined_tags,
                freeform_tags=pool.freeform_tags if pool.freeform_tags is not None else config.freeform_tags,
                opts=pulumi.ResourceOptions(
                    parent=self, depends_on=pool_dependencies,
                    ignore_changes=["nodeConfigDetails.size"] if pool.autoscale else None,
                ),
            )
        self.node_pool_ids = {key: pool.id for key, pool in self.node_pools.items()}
        addon_resources = {}
        addons = config.enabled_addons
        addon_dependencies = pool_dependencies + list(self.node_pools.values())
        for addon_name in sorted(addons, key=lambda key: (key != "CertManager", key)):
            addon = addons[addon_name]
            dependencies = addon_dependencies
            if addon_name == "KubernetesMetricsServer" and "CertManager" in addon_resources:
                dependencies = [*dependencies, addon_resources["CertManager"]]
            addon_resources[addon_name] = ce.Addon(
                f"{name}-addon-{addon_name}", addon_name=addon_name, cluster_id=self.cluster.id,
                version=addon.version, remove_addon_resources_on_delete=True,
                configurations=_addon_args(addon_name, addon, config, self.node_pool_ids),
                opts=pulumi.ResourceOptions(parent=self, depends_on=dependencies),
            )
        self.addon_ids = {key: resource.id for key, resource in addon_resources.items()}

        self.operator = None
        if config.operator is not None:
            self.operator = self._operator(
                name, config, cluster_compartment, network, ssh_public_keys, groups.rule_resources, protect,
            )
            if config.operator.instance_principal and config.iam.mode == "managed":
                self.iam.update(create_operator_iam(name, config, self.operator["id"], self.cluster.id,
                                                    cluster_compartment, child))

        self.register_outputs({
            "cluster_id": self.cluster_id, "endpoints": self.endpoints, "kubernetes_version": self.kubernetes_version,
            "node_pool_ids": self.node_pool_ids, "vcn_id": self.vcn_id, "subnet_ids": self.subnet_ids,
            "nsg_ids": self.nsg_ids, "operator": self.operator, "addon_ids": self.addon_ids,
            "iam": self.iam, "required_iam_statements": self.iam_statements,
        })

    def _operator(self, name, config, compartment, network, ssh_public_keys, rule_resources, protect):
        spec = config.operator.model_dump(exclude={"ssh_client_cidrs", "internet_egress", "instance_principal"})
        if spec["defined_tags"] is None:
            spec["defined_tags"] = config.defined_tags
        if spec["freeform_tags"] is None:
            spec["freeform_tags"] = config.freeform_tags
        vm = VmConfig(subnet_key="operator", assign_public_ip=False, **spec)
        component = VmGroup(
            f"{name}-operator", {"operator": vm}, compartment_id=compartment,
            subnet_refs={"operator": network.subnets["operator"] if network else self.subnet_ids["operator"]},
            nsg_refs={"operator": [self.nsg_ids["operator"]]}, ssh_public_keys=ssh_public_keys, protect=protect,
            opts=pulumi.ResourceOptions(parent=self, depends_on=[self.cluster, *rule_resources]),
        )
        return component.instances["operator"]["1"]
