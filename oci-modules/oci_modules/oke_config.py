"""Typed inputs for the reusable OKE component."""

import re
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, model_validator

from .config import ConfigModel, Key, NonEmpty, PreemptibleConfig, Tags, VcnConfig, ipv4_cidr, network_cidr, read_config

VcnNative = "OCI_VCN_IP_NATIVE"
Flannel = "FLANNEL_OVERLAY"
IPV4 = ["IPv4"]
DUAL_STACK = ["IPv4", "IPv6"]
CNI_FAMILIES = {VcnNative: (IPV4, DUAL_STACK), Flannel: (IPV4,)}


def cidrs_for_access(values, path):
    for value in values:
        if network_cidr(value).prefixlen == 0:
            raise ValueError(f"{path}: use specific client CIDRs instead of {value}")
    return values


class OkeNetworkConfig(ConfigModel):
    mode: Literal["create", "existing"] = "create"
    vcn: VcnConfig | None = None
    vcn_id: NonEmpty | None = None
    subnet_ids: dict[Key, NonEmpty] = Field(default_factory=dict)
    nsg_ids: dict[Key, NonEmpty] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_ownership(self) -> Self:
        if self.mode == "create" and (self.vcn_id or self.subnet_ids or self.nsg_ids):
            raise ValueError("existing VCN, subnet and NSG OCIDs require mode: existing")
        if self.mode == "existing" and self.vcn is not None:
            raise ValueError("vcn settings require mode: create")
        if self.vcn_id and not self.vcn_id.startswith("ocid1.vcn."):
            raise ValueError("vcn_id must be a VCN OCID")
        for role, subnet_id in self.subnet_ids.items():
            if not subnet_id.startswith("ocid1.subnet."):
                raise ValueError(f"subnet_ids.{role}: expected a subnet OCID")
        for role, group_id in self.nsg_ids.items():
            if not group_id.startswith("ocid1.networksecuritygroup."):
                raise ValueError(f"nsg_ids.{role}: expected an NSG OCID")
        return self


class ApiConfig(ConfigModel):
    public: bool = False
    client_cidrs: list[NonEmpty] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_clients(self) -> Self:
        cidrs_for_access(self.client_cidrs, "client_cidrs")
        if self.public and not self.client_cidrs:
            raise ValueError("client_cidrs is required when the API is public")
        return self


class AutoscaleConfig(ConfigModel):
    min_size: int = Field(ge=0)
    max_size: int = Field(ge=1)


class ManagedPoolConfig(Tags):
    size: int = Field(default=1, ge=0)
    shape: NonEmpty = "VM.Standard.E4.Flex"
    preemptible: PreemptibleConfig | None = None
    ocpus: float | None = Field(default=None, gt=0)
    memory_in_gbs: float | None = Field(default=None, gt=0)
    worker_subnet: Key = "workers"
    availability_domains: list[NonEmpty] = Field(default_factory=list)
    image_id: NonEmpty | None = None
    boot_volume_size_in_gbs: int | None = Field(default=None, ge=50, le=32768)
    ssh_public_keys: list[NonEmpty] = Field(default_factory=list)
    labels: dict[NonEmpty, str] = Field(default_factory=dict)
    max_pods_per_node: int | None = Field(default=None, ge=1, le=256)
    cloud_init: str | None = None
    cloud_init_path: NonEmpty | None = None
    autoscale: AutoscaleConfig | None = None

    @model_validator(mode="after")
    def validate_pool(self) -> Self:
        if self.cloud_init is not None and self.cloud_init_path is not None:
            raise ValueError("choose either cloud_init or cloud_init_path")
        if self.cloud_init is not None and not self.cloud_init.strip():
            raise ValueError("cloud_init is empty")
        if self.image_id and not self.image_id.startswith("ocid1.image."):
            raise ValueError("image_id must be an image OCID")
        if self.autoscale and not self.autoscale.min_size <= self.size <= self.autoscale.max_size:
            raise ValueError("size must be within autoscale.min_size and autoscale.max_size")
        if len(set(self.availability_domains)) != len(self.availability_domains):
            raise ValueError("availability_domains must be unique")
        if any("\n" in key or "\r" in key for key in self.ssh_public_keys):
            raise ValueError("ssh_public_keys: supply one public key per list entry")
        return self


class ListenerConfig(ConfigModel):
    port: int = Field(ge=1, le=65535)
    protocol: Literal["tcp", "udp"] = "tcp"
    client_cidrs: list[NonEmpty] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_networks(self) -> Self:
        for cidr in self.client_cidrs:
            network_cidr(cidr)
        return self


class LoadBalancerConfig(ConfigModel):
    listeners: dict[Key, ListenerConfig] = Field(default_factory=dict)


class AddonConfig(ConfigModel):
    enabled: bool = True
    version: NonEmpty | None = None
    configurations: dict[NonEmpty, str] = Field(default_factory=dict)


class OperatorConfig(Tags):
    ssh_client_cidrs: list[NonEmpty] = Field(min_length=1)
    ssh_public_keys: list[NonEmpty] | None = None
    shape: NonEmpty = "VM.Standard.E6.Flex"
    ocpus: float | None = Field(default=None, gt=0)
    memory_in_gbs: float | None = Field(default=None, gt=0)
    boot_volume_size_in_gbs: int | None = Field(default=None, ge=50, le=32768)
    cloud_init: str | None = None
    internet_egress: bool = False
    instance_principal: bool = False

    @model_validator(mode="after")
    def validate_clients(self) -> Self:
        cidrs_for_access(self.ssh_client_cidrs, "ssh_client_cidrs")
        for value in self.ssh_client_cidrs:
            ipv4_cidr(value)
        return self


class SelfManagedNodesIamConfig(ConfigModel):
    dynamic_group: NonEmpty | None = None
    instance_ids: list[NonEmpty] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_group(self) -> Self:
        if bool(self.dynamic_group) == bool(self.instance_ids):
            raise ValueError("choose either an existing dynamic_group or instance_ids")
        if self.dynamic_group:
            pattern = (r"ocid1\.dynamicgroup\.oc[0-9]+\.\.[a-z0-9]+" if self.dynamic_group.startswith("ocid1.")
                       else r"[a-zA-Z0-9_.-]+(?:/[a-zA-Z0-9_.-]+)?")
            if not re.fullmatch(pattern, self.dynamic_group):
                raise ValueError("dynamic_group: use a group name, domain/group, or dynamic group OCID")
        if any(not re.fullmatch(r"ocid1\.instance\.oc[0-9]+\.[a-z0-9-]+\.[a-z0-9]+", ocid)
               for ocid in self.instance_ids):
            raise ValueError("instance_ids: use compute instance OCIDs")
        if len(set(self.instance_ids)) != len(self.instance_ids):
            raise ValueError("instance_ids: duplicate instance OCIDs")
        return self


class OkeIamConfig(ConfigModel):
    mode: Literal["existing", "managed"] = "existing"
    policy_compartment_id: NonEmpty | None = None
    tenancy_id: NonEmpty | None = None
    self_managed_nodes: SelfManagedNodesIamConfig | None = None

    @model_validator(mode="after")
    def validate_scope(self) -> Self:
        for field in ("policy_compartment_id", "tenancy_id"):
            value = getattr(self, field)
            prefixes = ("ocid1.tenancy.",) if field == "tenancy_id" else ("ocid1.tenancy.", "ocid1.compartment.")
            if value and not value.startswith(prefixes):
                raise ValueError(f"{field}: expected a valid OCI tenancy or compartment OCID")
        if self.self_managed_nodes and self.self_managed_nodes.instance_ids and (
            self.mode != "managed" or not self.tenancy_id
        ):
            raise ValueError("self_managed_nodes.instance_ids: creating a group requires managed IAM and tenancy_id")
        return self


class OkeConfig(Tags):
    cluster_compartment_id: NonEmpty | None = None
    network_compartment_id: NonEmpty | None = None
    cluster_name: NonEmpty | None = Field(default=None, max_length=255)
    cluster_type: Literal["BASIC_CLUSTER", "ENHANCED_CLUSTER"] = "BASIC_CLUSTER"
    kubernetes_version: NonEmpty = Field(pattern=r"^v1\.[0-9]+\.[0-9]+$")
    cni: Literal["OCI_VCN_IP_NATIVE", "FLANNEL_OVERLAY"] = VcnNative
    ip_families: list[Literal["IPv4", "IPv6"]] = Field(default_factory=IPV4.copy)
    flannel_pods_cidr: NonEmpty | None = None
    services_cidr: NonEmpty | None = None
    api: ApiConfig = Field(default_factory=ApiConfig)
    network: OkeNetworkConfig = Field(default_factory=OkeNetworkConfig)
    node_pools: dict[Key, ManagedPoolConfig] = Field(min_length=1)
    worker_ssh_cidrs: list[NonEmpty] = Field(default_factory=list)
    worker_internet_egress: bool = False
    pod_internet_egress: bool = False
    internal_lb: LoadBalancerConfig | None = None
    public_lb: LoadBalancerConfig | None = None
    operator: OperatorConfig | None = None
    addons: dict[Key, AddonConfig] = Field(default_factory=dict)
    iam: OkeIamConfig = Field(default_factory=OkeIamConfig)

    @property
    def dual_stack(self) -> bool:
        return self.ip_families == DUAL_STACK

    @property
    def enabled_addons(self) -> dict[str, AddonConfig]:
        return {key: addon for key, addon in self.addons.items() if addon.enabled}

    @property
    def subnet_roles(self) -> dict[str, str]:
        roles = {"api": "api"}
        for pool in self.node_pools.values():
            roles[pool.worker_subnet] = "workers"
        if self.cni == VcnNative:
            roles["pods"] = "pods"
        for role in ("internal_lb", "public_lb", "operator"):
            if getattr(self, role) is not None:
                roles[role] = role
        return roles

    @model_validator(mode="after")
    def validate_topology(self) -> Self:
        if self.iam.self_managed_nodes and self.cluster_type != "ENHANCED_CLUSTER":
            raise ValueError("iam.self_managed_nodes: joining self-managed nodes requires an Enhanced cluster")
        if self.ip_families not in CNI_FAMILIES[self.cni]:
            raise ValueError(f"ip_families: {self.ip_families} is unsupported for {self.cni} in v1")
        if self.dual_stack and int(self.kubernetes_version.split(".")[1]) < 29:
            raise ValueError("kubernetes_version: dual stack requires Kubernetes 1.29 or later")
        if self.flannel_pods_cidr:
            ipv4_cidr(self.flannel_pods_cidr)
            if self.cni != Flannel:
                raise ValueError("flannel_pods_cidr is only valid for Flannel")
        if self.services_cidr:
            ipv4_cidr(self.services_cidr)
            if self.dual_stack:
                raise ValueError("services_cidr: use OKE-assigned service CIDRs on dual stack")
        reserved = {"api", "pods", "internal_lb", "public_lb", "operator"}
        for name, pool in self.node_pools.items():
            if pool.worker_subnet in reserved:
                raise ValueError(f"node_pools.{name}.worker_subnet: {pool.worker_subnet!r} is a reserved subnet role")
            if self.cni == Flannel and pool.max_pods_per_node is not None:
                raise ValueError(f"node_pools.{name}.max_pods_per_node: requires VCN-native pod networking")
        if self.cni == Flannel and self.pod_internet_egress:
            raise ValueError("pod_internet_egress: use worker_internet_egress with Flannel")
        for value in (*self.api.client_cidrs, *self.worker_ssh_cidrs):
            if network_cidr(value).version == 6 and not self.dual_stack:
                raise ValueError("api.client_cidrs and worker_ssh_cidrs require IPv4 unless dual stack is enabled")
        cidrs_for_access(self.worker_ssh_cidrs, "worker_ssh_cidrs")
        if self.cluster_type != "ENHANCED_CLUSTER" and self.enabled_addons:
            raise ValueError("addons: enabled OCI-managed add-ons require an Enhanced cluster")
        if "KubernetesMetricsServer" in self.enabled_addons and "CertManager" not in self.enabled_addons:
            raise ValueError("addons.KubernetesMetricsServer: enable addons.CertManager for its TLS dependency")
        essential = {"coredns", "kubeproxy", "flannel", "vcnnativepodnetworking", "observabilityagent",
                     "nodeproblemdetector"}
        if essential.intersection(name.lower().replace("-", "") for name in self.enabled_addons):
            raise ValueError("addons: essential add-ons are managed by OKE")
        autoscaled = [pool for pool in self.node_pools.values() if pool.autoscale is not None]
        autoscaler = self.enabled_addons.get("ClusterAutoscaler")
        if bool(autoscaled) != bool(autoscaler):
            raise ValueError("addons.ClusterAutoscaler and node_pools.*.autoscale must be enabled together")
        if autoscaled and not any(pool.autoscale is None and pool.size > 0 for pool in self.node_pools.values()):
            raise ValueError("node_pools: autoscaling requires a fixed-size pool with at least one worker")
        if autoscaler and {"nodes", "nodeGroupAutoDiscovery", "authType"} & autoscaler.configurations.keys():
            raise ValueError("addons.ClusterAutoscaler.configurations: nodes and auth are set by the module")
        return self


def load_oke_config(path: str | Path) -> OkeConfig:
    file = Path(path)
    config = OkeConfig.model_validate(read_config(file))
    for key, pool in config.node_pools.items():
        if pool.cloud_init_path is not None:
            script = file.parent / pool.cloud_init_path
            try:
                content = script.read_text(encoding="utf-8")
            except (OSError, UnicodeError) as error:
                raise ValueError(f"node_pools.{key}.cloud_init_path: could not read {script}") from error
            if not content.strip():
                raise ValueError(f"node_pools.{key}.cloud_init_path: {script} is empty")
            pool.cloud_init = content
            pool.cloud_init_path = None
    return config
