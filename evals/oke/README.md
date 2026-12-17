# Run OKE acceptance evals

Cases 1–6 inspect a deployed OKE stack. Case 7 deploys a private OKE stack and verifies its Object Storage checkpoint. See the [Pulumi project](../../oci-modules/README.md#deploy-oke-v1), [eval requirements](requirements.md), and [case catalog](cases.json).

| Case | Deployment and expected inputs | Checks |
| --- | --- | --- |
| 1. `flannel-private-ipv4` | [Deployment](scenarios/flannel-private-ipv4/deployment.yaml) · [Expected](scenarios/flannel-private-ipv4/expected.json) | New IPv4 VCN, private API, and ready managed workers. |
| 2. `native-existing-vcn` | [Deployment](scenarios/native-existing-vcn/deployment.yaml) · [Expected](scenarios/native-existing-vcn/expected.json) | Existing VCN and subnet ownership, mixed NSG ownership, and cross-compartment IAM. |
| 3. `native-dual-stack` | [Deployment](scenarios/native-dual-stack/deployment.yaml) · [Expected](scenarios/native-dual-stack/expected.json) | Dual-stack VCN-native placement, API access restrictions, and workload traffic over IPv4 and IPv6. |
| 4. `public-api-allowlist` | [Deployment](scenarios/public-api-allowlist/deployment.yaml) · [Expected](scenarios/public-api-allowlist/expected.json) | Public API from an approved client, denied TCP path from a separate public client, and private workers. |
| 5. `enhanced-addons-autoscale` | [Deployment](scenarios/enhanced-addons-autoscale/deployment.yaml) · [Expected](scenarios/enhanced-addons-autoscale/expected.json) · [Test workload](scenarios/enhanced-addons-autoscale/workload.yaml) | Enhanced add-ons, target pool scale-out, stable fixed pool, and drift after scaling. |
| 6. `private-operator-services` | [Deployment](scenarios/private-operator-services/deployment.yaml) · [Expected](scenarios/private-operator-services/expected.json) | Operator API connectivity and internal/public load balancer traffic and health. |
| 7. `object-storage-state` | [Deployment](fixtures/object-storage-state/deployment-input.yaml) · [Runner](fixtures/object-storage-state/run.py) | An applied OKE stack and its checkpoint in an existing, private OCI bucket. |

Copy the deployment and expected templates to `*.local.yaml` and `*.local.json` files. Set real compartment and resource OCIDs, reachable source CIDRs, and an OKE Kubernetes version available in your region. Apply the deployment with `okeInputFile` from the [OKE project](../../oci-modules/README.md#preview-and-connect). Keep the expected file aligned with the intended configuration. Run one cloud eval at a time and review the expected resources before applying each case.

To exercise the runner and fixture logic without deploying, run `.venv/bin/python -m unittest -v` from this directory after installing the reporting dependencies.

## Prerequisites

- An applied OKE stack and its stack name, OCI region, and, if needed, CLI profile. Authenticate Pulumi to the backend and OCI CLI to the correct tenancy. The identity needs read access to the cluster and relevant network and IAM resources. Use an authorized Kubernetes identity for live API checks.
- Python 3.10 or later, Pulumi, OCI CLI, and `kubectl`. The optional Bastion mode also needs OpenSSH, a trusted Bastion host key in your SSH known hosts, permission to create and delete sessions, and TCP 6443 allowed from the Bastion private endpoint to the API. The Bastion client CIDR allowlist needs to include the runner's egress address.
- A signed-in OCI Console in the correct tenancy and region when capturing screenshots. The CLI uses its own authentication. Supply screenshots and transcripts through the evidence manifest.
- For operator, IPv6, or denied-path checks, a suitable probe VM or reachable source. The VM can be reached through an existing OCI Bastion Managed SSH session when OpenSSH and the Oracle Cloud Agent Bastion plugin are enabled.

## Run one case

From this directory, install the independent reporting dependencies.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python run_eval.py --help
```

Run this example from a source that can reach the cluster's private endpoint. For an external runner use the Bastion command below. Set `--project` to the Pulumi project if you deployed from another directory. Set `--inputs` to a JSON file containing the desired values from the test plan, such as `cluster_name`, `kubernetes_version`, and `cluster_compartment_id`. Set `verify_cloud_init` to `true` if this deployment enables the test marker.

```sh
.venv/bin/python run_eval.py \
  --case flannel-private-ipv4 --stack oke-eval --region us-ashburn-1 \
  --kubeconfig ./probe.kubeconfig --inputs ./expected.local.json \
  --deployment-input ./deployment.local.yaml --wait-lock
```

For a direct tunnel, use the existing Bastion OCID. The runner generates a temporary key and kubeconfig and deletes the session after the probe. With a nondefault OCI CLI profile, use `--profile` or pass a kubeconfig with its desired authentication context.

```sh
.venv/bin/python run_eval.py \
  --case flannel-private-ipv4 --stack oke-eval --region us-ashburn-1 \
  --bastion-id '<bastion-ocid>' --inputs ./expected.json --wait-lock
```

Pass `--outputs path/to/oke.json` to use an explicit export from `pulumi stack output oke --json --stack <stack>`. This is useful if the probe can reach the API and OCI but cannot reach the Pulumi backend. Keep the export tied to the same stack and run.

Pass `--deployment-input path/to/deployed.yaml` to retain the exact Pulumi input and its SHA-256 digest. The Word report embeds the input as copyable text in an appendix linked from the summary. Retain any external cloud-init scripts alongside the deployment input when the case uses them.

### Case 7 with existing OCI Object Storage state

Run the Object Storage fixture with the existing private bucket name and region, the local AWS profile for the OCI Customer Secret Key, and the OKE compartment OCID. Use the same Python environment as the report runner. Add `--preflight` to check access while a previous eval is still deployed. The deployment uses a dedicated prefix and stack. Its Word report links to the full `pulumi preview`, `pulumi up`, and `pulumi stack output` transcripts in the run folder. OCI CLI confirms the cluster lifecycle and lists checkpoint object metadata from the same prefix. [Object Storage fixture](fixtures/object-storage-state/run.py)

The supplied fixture targets OKE in `us-ashburn-1` with Kubernetes `v1.36.1`. Install the Pulumi project's dependencies in `../../oci-modules/venv`, then run from this directory:

```sh
.venv/bin/python fixtures/object-storage-state/run.py \
  --bucket '<existing-private-bucket>' --bucket-region '<bucket-region>' \
  --aws-profile '<oci-s3-profile>' --compartment '<compartment-ocid>' --wait-lock
```

By default all cases on one account share `~/.cache/oke-eval/eval.lock`. A busy lock exits with status 2 unless `--wait-lock` is set. If runners use separate hosts or accounts, configure the CI system to queue all OKE evals in the same concurrency group. A local lock coordinates processes that use the same file.

### Use an existing Bastion VM over a DRG

Run the eval from the Bastion VM, or run the private probe there and attach its evidence. For a new IPv4 OKE VCN, merge the following example into the OKE deployment configuration. Substitute the shared DRG OCID and choose an API subnet CIDR that fits the new VCN. This example uses `10.25.0.242/32` as the exact API client source.

```yaml
api:
  public: false
  client_cidrs: [10.25.0.242/32]
network:
  mode: create
  vcn:
    gateways:
      drg:
        mode: attach
        existing_drg_id: ocid1.drg.oc1.iad.replace-with-shared-drg
    subnets:
      api:
        cidr: 10.50.0.0/24
        route_rules:
          - destination: 10.25.0.242/32
            target: drg
```

On the Bastion side, route the OKE API subnet CIDR through the DRG and allow TCP 6443 outbound. Verify that the DRG route tables and import distributions carry both paths. Use the Bastion subnet's effective source IP if a firewall or NAT changes it. Run the positive probe from the Bastion VM and use a different source for the negative allowlist test. [OCI DRG attachments and route import](https://docs.oracle.com/en-us/iaas/Content/Network/Tasks/drg-create-attachment.htm)

## Existing VCN case

For a disposable existing-network fixture, copy [fixture.example.yaml](fixtures/native-existing-vcn/fixture.example.yaml) to `fixture.yaml` in the fixture project and set the compartment, DRG, and client values. Preview and deploy that fixture before taking the baseline. Use its `vcn_id`, `subnet_ids`, and `api_nsg_id` outputs in the OKE deployment and expected JSON.

Before deployment, create an inputs JSON file with `existing_vcn_id`, `existing_subnet_ids` keyed by role, `reused_nsg_ids` keyed by role, and `network_compartment_id`. Include at least one reused NSG and omit at least one role NSG in both the deploy configuration and the expectation file. During the pre-apply capture, the runner records the selected subnet associations, route rules, security lists and reused NSGs.

```sh
.venv/bin/python run_eval.py --case snapshot-existing \
  --region us-ashburn-1 --inputs ./existing-network.json --wait-lock
```

After the deployment, use `--case native-existing-vcn --stack oke-eval --region us-ashburn-1 --inputs ./existing-network.json --baseline <run-directory>/baseline.json` and add your kubeconfig or Bastion arguments. An existing-VCN pass requires the baseline and evidence of cross-compartment IAM. If the suite manages IAM, it also compares the live policy statements with the exported runtime statements.

## Probe and screenshot evidence

For `public-api-allowlist`, include `api_client_cidrs` in the inputs JSON. Use a public kubeconfig from an approved client. For the denied probe, use a second source with a known route outside those CIDRs. An HTTP response from the API establishes that TCP reached it.

Copy [clients.example.yaml](fixtures/public-api-clients/clients.example.yaml) to `clients.yaml` within the public API client fixture project. Configure `sshSourceCidr` to match the Bastion route and set `compartmentId` and `sshPublicKey`. The fixture gives the two clients separate public IPv4 addresses and a shared Internet Gateway route. BA1 reaches their SSH ports on private IPv4. Use the approved client's public IPv4 as a single `/32` and record the OCI VNIC addresses and client routes. Set `verify_private_workers` if the case expects a private worker subnet and workers with private-only addresses.

For `native-dual-stack`, use a dual-stack VM or network location for IPv6 evidence. If you reach the VM through Managed SSH over IPv4, run the IPv6 command on the VM. Save the authenticated API result, the denied IPv4 and IPv6 connection attempts from unapproved sources, and IPv4 and IPv6 workload responses. Record routing evidence and the actual source for each denied attempt. For commercial OCI regions, the runner uses `oci raw-request` when an older CLI omits the cluster's dual-stack fields.

For `enhanced-addons-autoscale`, create the `oke-eval-autoscale` namespace and apply the [test workload](scenarios/enhanced-addons-autoscale/workload.yaml). The two replicas target the workload pool and require separate nodes. Capture the target and fixed pool sizes before and after applying an approved load workload. Record the target pool bounds. Keep the follow-up Pulumi preview and the evidence of workload cleanup. For `private-operator-services`, record the operator's successful API request and check both load balancers' attachments, health, and client paths.

For a policy created by the deployment, capture the OCI Console **Policy details** page before teardown. Show the policy name, owning compartment, and complete statements. Attach the screenshots to `managed-runtime-policy` so the Word checks table links them alongside the captured `oci iam policy get` output. For the existing VCN case, attach evidence of pre-existing grants to `cross-compartment-iam`.

A reviewer can supply the evidence gathered from those sources, or the Console, in a manifest. Use the manual assertion IDs in [cases.json](cases.json) or an automatic check ID from `result.json`. Attachments to automatic checks supplement the runner's verdict. Add `mixed-nsg-ownership` for the existing network case. Paths are relative to the manifest. The runner includes supplied screenshots in Word and copies CLI transcripts beside the report.

```json
{
  "case": "public-api-allowlist",
  "region": "us-ashburn-1",
  "cluster_id": "ocid1.cluster.oc1.iad.example",
  "checks": {
    "public-denied-api": {
      "status": "PASS",
      "observed": "TCP 6443 timed out from approved eval probe B, whose egress CIDR is outside the API allowlist. The transcript includes the verified route and source IP.",
      "files": ["probe-b.txt"],
      "screenshots": [
        {"file": "api-nsg.png", "caption": "Console view of the API NSG client rules"}
      ]
    }
  }
}
```

Pass `--evidence path/to/manifest.json`. Review attachments for credentials and bootstrap data before including them. Each run writes a timestamped folder under `runs/` with `evidence.docx`, `result.json`, command output, and any imported exhibits. A case returns 0 for PASS, 1 for FAIL, and 2 for BLOCKED. A BLOCKED result means you can rerun the same case with the missing evidence.
