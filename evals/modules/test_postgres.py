"""Offline tests for the PostgreSQL inputs and resource wiring."""

from pathlib import Path
import unittest

import pulumi
from pulumi.runtime import Mocks, set_mocks
from pulumi.runtime.rpc import is_rpc_secret

from oci_modules import Postgres, load_postgres_config
from oci_modules.postgres import deploy_postgres
from oci_modules.postgres_config import PostgresProjectConfig


EXAMPLES = Path(__file__).resolve().parents[2] / "examples" / "postgres"
COMPARTMENT = "ocid1.compartment.oc1..example"
SUBNET = "ocid1.subnet.oc1.iad.replace-me"


class PostgresMocks(Mocks):
    def __init__(self):
        self.resources = {}

    def new_resource(self, args):
        self.resources[args.typ, args.name] = args.inputs
        return f"{args.name}-id", args.inputs

    def call(self, args):
        if args.token == "oci:Core/getSubnet:getSubnet":
            return {"vcnId": "test-vcn", "prohibitPublicIpOnVnic": args.args["subnetId"] == SUBNET}
        if args.token == "oci:Core/getServices:getServices":
            return {"services": [{"id": "test-service", "name": "All IAD Services In Oracle Services Network",
                                  "cidrBlock": "all-iad-services-in-oracle-services-network"}]}
        if args.token == "oci:Core/getNetworkSecurityGroup:getNetworkSecurityGroup":
            return {"vcnId": "test-vcn"}
        if args.token == "oci:Psql/getDbSystemConnectionDetail:getDbSystemConnectionDetail":
            return {"primaryDbEndpoints": [{"fqdn": "primary.example", "ipAddress": "10.75.2.5", "port": 5432}],
                    "readerEndpoints": [], "caCertificate": "test-ca"}
        raise AssertionError(f"Unexpected provider call {args.token}")


class PostgresTests(unittest.TestCase):
    def test_all_example_inputs_load(self):
        for filename in ("private-db.yaml", "existing-network.yaml", "read-replica-autoscaling.yaml"):
            with self.subTest(filename=filename):
                self.assertIsInstance(load_postgres_config(EXAMPLES / filename), PostgresProjectConfig)

    def test_autoscaling_rejects_inconsistent_config(self):
        config = load_postgres_config(EXAMPLES / "read-replica-autoscaling.yaml").model_dump()
        config["postgres"]["reader_endpoint"] = False
        with self.assertRaisesRegex(ValueError, "enable reader_endpoint"):
            PostgresProjectConfig.model_validate(config)
        config["postgres"]["reader_endpoint"] = True
        config["postgres"]["autoscaling"]["maximum_count"] = 1
        with self.assertRaisesRegex(ValueError, "within replica bounds"):
            PostgresProjectConfig.model_validate(config)

    @pulumi.runtime.test
    def test_daily_backup_example_registers_an_oci_backup_policy(self):
        mocks = PostgresMocks()
        set_mocks(mocks)
        database = deploy_postgres(
            "backups", load_postgres_config(EXAMPLES / "private-db.yaml"),
            compartment_id=COMPARTMENT, admin_password="example-password",
        )

        def verify(_):
            db = mocks.resources["oci:Psql/dbSystem:DbSystem", "backups"]
            self.assertEqual(db["managementPolicy"]["backupPolicy"], {
                "kind": "DAILY", "backupStart": "04:00", "retentionDays": 7,
            })

        return pulumi.Output.from_input(database.outputs).apply(verify)

    @pulumi.runtime.test
    def test_autoscaling_and_primary_outputs(self):
        mocks = PostgresMocks()
        set_mocks(mocks)
        database = deploy_postgres(
            "scaling", load_postgres_config(EXAMPLES / "read-replica-autoscaling.yaml"),
            compartment_id=COMPARTMENT, admin_password="example-password",
        )

        def verify(outputs):
            db = mocks.resources["oci:Psql/dbSystem:DbSystem", "scaling"]
            network = db["networkDetails"]
            self.assertEqual(network["subnetId"], "scaling-network-subnet-database-id")
            self.assertEqual(network["nsgIds"], ["scaling-database-id"])
            self.assertTrue(network["isReaderEndpointEnabled"])
            client_list = mocks.resources["oci:Core/securityList:SecurityList", "scaling-network-security-subnet-clients"]
            self.assertIn(
                {"destination": "10.75.2.0/24", "destinationType": "CIDR_BLOCK", "protocol": "6",
                 "stateless": False, "tcpOptions": {"min": 5432, "max": 5432}},
                client_list["egressSecurityRules"],
            )
            details = db["credentials"]
            if not is_rpc_secret(details):
                details = details["passwordDetails"]
                if not is_rpc_secret(details):
                    details = details["password"]
            self.assertTrue(is_rpc_secret(details))
            target, = db["managementPolicy"]["autoscalingPolicy"]["targets"]
            self.assertEqual(target["scalingTarget"], "READ_REPLICAS")
            self.assertEqual(target["capacity"], {"minimumCount": 1, "maximumCount": 3})
            threshold, schedule = target["policies"]
            self.assertEqual([rule["operator"] for rule in threshold["rules"]], ["GTE", "LTE"])
            self.assertEqual(schedule["executionSchedule"]["timezone"], "UTC")
            iam = mocks.resources["oci:Identity/policy:Policy", "scaling-autoscaling"]
            self.assertEqual(iam["compartmentId"], COMPARTMENT)
            self.assertEqual(iam["statements"], [
                f"Allow any-user to manage virtual-network-family in compartment id {COMPARTMENT} "
                "where all {request.principal.type = 'postgresqldbsystem', request.principal.id = 'scaling-id'}",
            ])
            self.assertEqual(outputs["iam_policy_id"], "scaling-autoscaling-id")
            self.assertEqual(outputs["primary_endpoints"][0]["fqdn"], "primary.example")
            self.assertNotIn("credentials", outputs)

        return pulumi.Output.from_input(database.outputs).apply(verify)

    @pulumi.runtime.test
    def test_existing_subnet_and_nsg_are_reused(self):
        mocks = PostgresMocks()
        set_mocks(mocks)
        config = load_postgres_config(EXAMPLES / "existing-network.yaml")
        database = Postgres("existing", config.postgres, compartment_id=COMPARTMENT,
                            admin_password="example-password")

        def verify(outputs):
            db = mocks.resources["oci:Psql/dbSystem:DbSystem", "existing"]
            self.assertEqual(db["networkDetails"]["subnetId"], SUBNET)
            self.assertEqual(db["networkDetails"]["nsgIds"], [config.postgres.nsgs["database"].existing_id])
            self.assertEqual(db["configId"], "existing-config-id")
            self.assertEqual(outputs["vcn_id"], "test-vcn")
            self.assertFalse(any(token.startswith("oci:Core/") for token, _ in mocks.resources))

        return pulumi.Output.from_input(database.outputs).apply(verify)
