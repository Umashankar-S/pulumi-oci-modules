# PostgreSQL acceptance evaluation

These cases follow the reusable execution and Word evidence requirements in [requirements.md](../oke/requirements.md). See [cases.json](cases.json) for case IDs, prerequisites, and pass criteria. Deployments are operator-managed. The runner reads a deployed stack, verifies OCI state and runs authenticated SQL inside the approved private network. The operator owns preview, apply, and teardown.

Use the repository's module environment with the pinned provider, OCI CLI with current PostgreSQL autoscaling support, `psql`, and the [report dependencies](../oke/requirements.txt). Set up a private client path and a libpq password file readable only by the probe user (`PGPASSFILE` or `~/.pgpass`). Add the administrator's entries for the primary and reader FQDNs as needed. The runner uses the CA returned by OCI and requires hostname and certificate verification.

## Run a case

1. Copy the relevant [example](../../examples/postgres/) and edit the configuration for the target region, compartment, and approved client network. Copy the matching JSON from [scenarios](scenarios/) and set the independent expected values. Keep all credentials in the secrets provider or CLI environment.
2. For `existing-private-network`, fill in the actual existing subnet and NSG IDs in the expectations file. Run the baseline command before deploying and save the path it prints. The runner captures the subnet, route table, security lists, NSG, and NSG rules.
3. Review `pulumi preview --diff` before applying. Keep the exact deployment input and any stack values needed to reproduce the deployment with credentials masked.
4. For `native-replica-autoscaling`, record the DB ID and starting instance count in a JSON file from OCI, set a scheduled target above the current replica count, and wait for OCI to finish the scale-out work request. Use a schedule within the approved test window and update the expectations to match. Pass the work request OCID and the baseline JSON to the runner to verify that OCI added a replica.
5. Run from the repository root using the same OCI region and identity used for deployment. Keep case windows serialized. Review and tear down the operator-managed deployment when it is no longer needed.

```sh
PYTHONPATH=oci-modules python -m evals.postgres.run_eval \
  --case existing-private-network --region us-ashburn-1 \
  --capture-baseline --expected /path/to/existing-network.local.json

PYTHONPATH=oci-modules python -m evals.postgres.run_eval \
  --case new-private-db --region us-ashburn-1 --stack postgres-eval \
  --deployment examples/postgres/private-db.yaml \
  --expected evals/postgres/scenarios/new-private-db.json
```

Use `--profile` for an OCI CLI profile, `--project` for a custom Pulumi project directory, `--baseline` for the pre-deployment snapshot, and `--scale-work-request` with `--scale-baseline` for runtime autoscaling evidence. The runner holds one file lock across all case IDs for each evidence run. Use `--wait-lock` to wait for an active run. When capturing a baseline and deploying separately, coordinate the entire case window to avoid overlapping deployments.

To capture the autoscaling baseline before the first policy action, use the deployed DB OCID and the same OCI region and profile as the evaluation.

```sh
oci psql db-system get --db-system-id '<db-system-ocid>' \
  --region us-ashburn-1 --output json \
  --query 'data.{id:id,"instance-count":"instance-count"}' > scale-baseline.json
```

If an older OCI CLI omits autoscaling or reader fields, use `--psql-raw-api` in commercial OCI regions. The runner archives the signed OCI API response in this mode.

## Evidence

Each run writes a restricted timestamped folder under `evals/postgres/runs` with archived deployment and expectations, hashes, OCI JSON, probe transcripts, `result.json`, and a Word report. A contradictory observation is `FAIL`. Missing prerequisites and evidence are `BLOCKED`. The runner prefers `FAIL` if a run has both results. The exit status is 0 for `PASS`, 1 for `FAIL`, and 2 for `BLOCKED`.

Optionally add approved Console captures or sanitized CLI transcripts with `--evidence-manifest`. Use check IDs from `result.json` as keys. Each value can contain `files` (paths to sanitized transcripts) and `screenshots` (objects with `file` and `caption`). Resolve paths relative to the manifest. In each caption name the Console view, resource, and capture source. Reopen the generated report to verify the layout, screenshot legibility, internal links, and deployment appendix before delivery.
