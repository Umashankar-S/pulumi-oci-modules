"""Typed YAML, JSON, and Python inputs for OCI Database with PostgreSQL."""

from pathlib import Path
from typing import Literal, Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, model_validator

from .config import ConfigModel, Key, NonEmpty, Tags, VcnConfig, read_config
from .nsg import NsgConfig


class PostgresStorage(ConfigModel):
    is_regionally_durable: bool = True
    availability_domain: NonEmpty | None = None
    iops: NonEmpty | None = None

    @model_validator(mode="after")
    def validate_placement(self) -> Self:
        if self.is_regionally_durable == (self.availability_domain is not None):
            raise ValueError("availability_domain is required only for AD-local storage")
        return self


class PostgresBackup(ConfigModel):
    kind: Literal["DAILY", "WEEKLY", "MONTHLY", "NONE"]
    backup_start: NonEmpty | None = None
    retention_days: int | None = Field(default=None, ge=1, le=35)
    days_of_the_weeks: list[Literal["MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY"]] = Field(default_factory=list)
    days_of_the_months: list[int] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_schedule(self) -> Self:
        if self.kind == "NONE":
            if self.backup_start or self.retention_days is not None:
                raise ValueError("backup_start and retention_days apply to enabled backups")
        elif self.backup_start is None or self.retention_days is None:
            raise ValueError("scheduled backups require backup_start and retention_days")
        if bool(self.days_of_the_weeks) != (self.kind == "WEEKLY"):
            raise ValueError("specify days_of_the_weeks only for a weekly backup")
        if bool(self.days_of_the_months) != (self.kind == "MONTHLY") or any(
            not 1 <= day <= 28 for day in self.days_of_the_months
        ):
            raise ValueError("days_of_the_months must be within 1–28 and apply to monthly backups")
        return self


class PostgresIamConfig(ConfigModel):
    mode: Literal["external", "managed"] = "external"
    policy_compartment_id: NonEmpty | None = None

    @model_validator(mode="after")
    def validate_scope(self) -> Self:
        if self.policy_compartment_id and self.mode != "managed":
            raise ValueError("iam.policy_compartment_id applies to managed IAM")
        return self


class PostgresConfiguration(ConfigModel):
    existing_id: NonEmpty | None = None
    overrides: dict[NonEmpty, NonEmpty] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_source(self) -> Self:
        if bool(self.existing_id) == bool(self.overrides):
            raise ValueError("specify either existing_id or configuration overrides")
        if self.existing_id and not self.existing_id.startswith("ocid1."):
            raise ValueError("existing_id must be an OCI PostgreSQL configuration OCID")
        return self


class ReplicaThresholdRule(ConfigModel):
    threshold: float = Field(ge=0)
    adjustment_count: int = Field(default=1, ge=1)
    evaluation_window_in_seconds: int = Field(default=300, gt=0)
    cool_down_in_seconds: int = Field(default=600, ge=0)


class ReplicaMetricPolicy(ConfigModel):
    metric: Literal["CPU_UTILIZATION", "DATABASE_CONNECTIONS"]
    is_enabled: bool = True
    scale_out: ReplicaThresholdRule
    scale_in: ReplicaThresholdRule | None = None

    @model_validator(mode="after")
    def validate_thresholds(self) -> Self:
        if self.scale_in and self.scale_in.threshold >= self.scale_out.threshold:
            raise ValueError("scale-in threshold must be below scale-out threshold")
        if self.metric == "CPU_UTILIZATION" and self.scale_out.threshold > 100:
            raise ValueError("CPU utilization thresholds must be at most 100")
        return self


class ReplicaSchedulePolicy(ConfigModel):
    expression: NonEmpty
    timezone: NonEmpty = "UTC"
    target_capacity: int = Field(ge=0)
    is_enabled: bool = True

    @model_validator(mode="after")
    def validate_schedule(self) -> Self:
        if len(self.expression.split()) not in (6, 7):
            raise ValueError("expression must be a six- or seven-field Quartz cron expression")
        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError) as error:
            raise ValueError("timezone must be an IANA time zone") from error
        return self


class PostgresAutoscaling(ConfigModel):
    is_enabled: bool = True
    minimum_count: int = Field(ge=0)
    maximum_count: int = Field(ge=0)
    metrics: dict[Key, ReplicaMetricPolicy] = Field(default_factory=dict, max_length=2)
    schedules: dict[Key, ReplicaSchedulePolicy] = Field(default_factory=dict, max_length=6)

    @model_validator(mode="after")
    def validate_policies(self) -> Self:
        if self.minimum_count > self.maximum_count:
            raise ValueError("minimum_count must be at most maximum_count")
        if len({policy.metric for policy in self.metrics.values()}) != len(self.metrics):
            raise ValueError("only one policy per metric is allowed")
        for name, policy in self.schedules.items():
            if not self.minimum_count <= policy.target_capacity <= self.maximum_count:
                raise ValueError(f"schedules.{name}.target_capacity must be within replica bounds")
        return self


class PostgresConfig(Tags):
    compartment_id: NonEmpty | None = None
    display_name: NonEmpty | None = None
    description: NonEmpty | None = None
    db_version: NonEmpty
    shape: NonEmpty
    instance_count: int = Field(default=1, ge=1)
    ocpus: int | None = Field(default=None, ge=1)
    memory_gbs: int | None = Field(default=None, ge=1)
    admin_username: NonEmpty
    subnet_key: Key | None = None
    subnet_id: NonEmpty | None = None
    nsgs: dict[Key, NsgConfig] = Field(default_factory=dict, max_length=5)
    reader_endpoint: bool = False
    storage: PostgresStorage = Field(default_factory=PostgresStorage)
    backup: PostgresBackup | None = None
    maintenance_window_start: NonEmpty | None = None
    configuration: PostgresConfiguration | None = None
    autoscaling: PostgresAutoscaling | None = None
    iam: PostgresIamConfig = Field(default_factory=PostgresIamConfig)

    @model_validator(mode="after")
    def validate_settings(self) -> Self:
        if self.subnet_key and self.subnet_id:
            raise ValueError("specify either subnet_key or subnet_id")
        if self.subnet_id and not self.subnet_id.startswith("ocid1.subnet."):
            raise ValueError("subnet_id must be a subnet OCID")
        if self.shape.endswith(".Flex"):
            if self.ocpus is None or self.memory_gbs is None:
                raise ValueError("a flexible shape requires ocpus and memory_gbs")
        elif self.ocpus is not None or self.memory_gbs is not None:
            raise ValueError("ocpus and memory_gbs apply to flexible shapes")
        if self.iam.mode == "managed" and self.autoscaling is None:
            raise ValueError("managed IAM requires an autoscaling block")
        if self.autoscaling and self.autoscaling.is_enabled and not self.reader_endpoint:
            raise ValueError("enable reader_endpoint to enable replica autoscaling")
        return self


class PostgresProjectConfig(ConfigModel):
    vcn: VcnConfig | None = None
    postgres: PostgresConfig

    @model_validator(mode="after")
    def validate_subnet(self) -> Self:
        if self.vcn is not None:
            subnet = self.vcn.subnets.get(self.postgres.subnet_key or "")
            if subnet is None or subnet.type != "private":
                raise ValueError("postgres.subnet_key must select a private subnet from vcn.subnets")
        return self


def load_postgres_config(path: str | Path) -> PostgresProjectConfig:
    return PostgresProjectConfig.model_validate(read_config(path))
