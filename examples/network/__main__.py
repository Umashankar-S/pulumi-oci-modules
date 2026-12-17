import pulumi

from oci_modules import load_config
from oci_modules.network import Vcn


stack = pulumi.Config()
inputs = load_config(stack.get("inputFile") or "private-vcn.yaml")
if inputs.vcn is None:
    raise ValueError("The input file must define vcn.")

network = Vcn("network", inputs.vcn, compartment_id=stack.get("compartmentId"),
              protect=stack.get_bool("protectResources", default=True))
pulumi.export("vcn_id", network.vcn_id)
pulumi.export("subnet_ids", {key: subnet.id for key, subnet in network.subnets.items()})
pulumi.export("route_tables", network.route_tables)
pulumi.export("gateways", network.gateways)
pulumi.export("drg_attachment_id", network.drg_attachment_id)
