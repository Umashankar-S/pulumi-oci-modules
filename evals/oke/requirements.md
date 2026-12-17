# OKE acceptance eval requirements

Use the shared requirements below for future infrastructure projects. Keep the acceptance runner, case definitions, and evidence outside the module under test, such as in `evals/<project>/`. The OKE checks at the end of this file show how to apply the requirements to a specific project. [OKE case definitions](cases.json)

## Reusable execution requirements

- Define each case with a stable ID, a description of the behavior it tests, its prerequisites, and explicit pass criteria. Use the deployed stack or its exported outputs to identify live resources. Compare actual state with expectations supplied separately from the deployment outputs.
- Run one case at a time. Hold a shared lock across all case IDs through baseline capture, any deployment that the eval owns, probing, cleanup, and final evidence writes. Use a shared lock file on one host or a queued concurrency group across CI hosts.
- Keep provisioning and test workload actions within the approved scope. Review an infrastructure preview before applying an eval-owned deployment. Record cleanup failures as part of the eval evidence.
- Use provider CLI or API output to verify resource state and authenticated probes to verify runtime behavior. For existing resources, take a baseline before deployment when the case needs to verify that state or ownership was preserved.
- Report `PASS` when evidence establishes the expected behavior, `FAIL` when an observation contradicts it, and `BLOCKED` when a prerequisite or evidence is missing. A failed assertion takes precedence over blocked assertions in the overall result. A screenshot supports the assertions it visibly establishes.

## Reusable evidence and Word report requirements

- Save one evidence folder per run. Include the exact deployment YAML or JSON used, its SHA-256 digest, any referenced inputs required to reproduce the deployment, the machine-readable results, full captured CLI output, probe transcripts, and approved screenshots. Record the case ID, stack or deployment ID, environment or region, run timestamp, and overall result.
- Embed the archived Pulumi deployment input in a copyable Word appendix for each case. Link to it from the report summary.
- Prefer taking screenshots from the signed-in browser or Console when access is available. Accept operator-supplied captures as a fallback and identify their source in the caption. Record the relevant resource and Console view so reviewers can match the screenshot to the check. Keep the original image with the run evidence.
- Use one row per assertion in the **Checks** table. Put both the expected and observed behavior in the **Description** column.

  | Check | Result | Description | References |
  | --- | --- | --- | --- |
  | Stable assertion ID | `PASS`, `FAIL`, or `BLOCKED` | Expected behavior and observed result | Links to supporting screenshots and command evidence |

- Place numbered, captioned images in a **Screenshot references** section below the table. Each screenshot link in a check row must jump to its corresponding image in the same Word document. Put the CLI commands and searchable output excerpts below the checks, with links from the relevant rows. Keep full CLI output in the run folder.
- Mask credentials and sensitive bootstrap metadata in captured output. Review screenshots and supplied transcripts before attaching them. Use restricted run folders. Render the Word report and verify its table layout, screenshot legibility, and internal link targets before delivery.

## OCI OKE execution and private probes

- Pin Kubernetes `v1.36.1` in new eval deployment YAML and in the corresponding expected inputs. Before deploying, confirm that the target region offers the exact patch version and that the case's worker image and requested add-ons support it.
- Accept the Pulumi stack, OCI region, optional OCI CLI profile, case-specific expectations, and optional evidence manifest. Read actual OCIDs from stack outputs. Use OCI CLI for resource state and authenticated Kubernetes probes for worker readiness.
- Accept an explicit kubeconfig from a reachable source. Verify that its active endpoint belongs to the selected cluster before running Kubernetes checks.
- Support an OCI Bastion SSH port-forward to the private API over IPv4. Bind the tunnel to loopback, validate SSH host keys and Kubernetes TLS, use a short-lived key and session, and close both before releasing the lock.
- Use an existing authorized Bastion VM or OCI Bastion Managed SSH to reach a private probe VM where needed. Record the probe host, actual source IP, destination, address family, and result. Probe IPv6 from a dual-stack source. For a negative allowlist check include independent routing evidence and a source outside the allowlist.

### Kubernetes and add-on references

- Link the worker-readiness check to captured `kubectl get nodes` output. Show each relevant node's readiness, internal IP, and Kubernetes version in the Description. An OCI Console node pool screenshot can supplement the Kubernetes result.
- For add-on cases, retain OCI CLI add-on names and lifecycle states or a Console screenshot alongside the functional probe. For Metrics Server, link `kubectl top nodes` output. For Cluster Autoscaler, link the workload and before-and-after pool size evidence. A Console screenshot documents the listed add-on state, while runtime checks establish the behavior exercised by the case.
- For cases that exercise Kubernetes workloads or load balancers, attach the relevant `kubectl get pods -o wide`, `kubectl get services -o wide`, or `kubectl get endpointslices` output, as applicable. Pair object state with the observed request or connectivity probe result.
- For each Kubernetes Service of type `LoadBalancer`, retain `kubectl describe service` output and match its assigned address to the provider load balancer. Link Console screenshots of the load balancer details and backend health, along with CLI evidence for subnet and security group attachment and a request from the intended client. When tearing down the eval, delete the test Services and confirm the load balancers are gone before deleting their subnets.

### IAM policy references

- For each IAM policy the deployment creates, capture its OCI Console **Policy details** page after deployment and before teardown. Include the policy name, owning compartment, and all policy statements. Take additional screenshots if the statements span multiple views.
- Archive the corresponding `oci iam policy get` output. Link the Console screenshots and CLI evidence from the IAM check row in the Word report. Compare the statements with the expected principals, permissions, conditions, and target compartments.
- When a case uses existing IAM grants, record their ownership as existing and capture the relevant policy evidence where read access permits. Record any missing evidence in the check result.

## Case coverage

| Case | Evidence |
| --- | --- |
| New private Flannel IPv4 | Basic cluster, CNI, IPv4, private API and worker subnets, worker Ready, optional cloud-init marker |
| Existing VCN-native IPv4 | Independent compartment IDs, same VCN and subnets, at least one reused NSG and one newly allocated role NSG, before/after route and security rules, IAM evidence |
| VCN-native dual stack | IPv4 and IPv6 cluster families, public dual-stack role subnets, private API policy, approved and unapproved probes, pod and Service connectivity |
| Public API allowlist | Public endpoint, configured API NSG client CIDRs, authorized Kubernetes request, denied request from an independent source |
| Enhanced add-ons and autoscaling | Certificate Manager, Metrics Server and Cluster Autoscaler, node metrics, target versus fixed pool sizes, follow-up Pulumi preview |
| Private operator and Services | Operator has no public IP, operator can reach the API, internal and public Services have correct placement, NSGs, backend health and client reachability |
| Existing Object Storage state | Existing private bucket, dedicated state prefix, full Pulumi preview, apply, and stack output transcripts, active OKE cluster, and checkpoint object metadata from OCI |
