import pulumi

from oci_modules import load_postgres_config
from oci_modules.postgres import deploy_postgres


stack = pulumi.Config()
database = deploy_postgres(
    "postgres", load_postgres_config(stack.get("inputFile") or "private-db.yaml"),
    admin_password=stack.require_secret("postgresAdminPassword"),
    compartment_id=stack.get("compartmentId"), subnet_id=stack.get("subnetId"),
    protect=stack.get_bool("protectResources", default=True),
)
pulumi.export("postgres", database.outputs)
