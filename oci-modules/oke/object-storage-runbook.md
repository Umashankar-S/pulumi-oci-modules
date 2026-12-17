# Deploy OKE manually with OCI Object Storage state

Use this runbook to deploy the Case 7 topology from `oci-modules`. The input defines a Basic OKE cluster with Flannel, one managed node pool, a private Kubernetes API, and private worker subnets. Case 7 used Kubernetes `v1.36.1` in Ashburn. [Case 7 evidence](../../eval_evidence/case-07-oci-object-storage-state.docx)

## 1. Prepare access and deployment inputs

- Install Pulumi and OCI CLI and authenticate the OCI provider and CLI to the target tenancy. Set the compartment OCID for the new cluster and VCN. [OCI provider setup](https://www.pulumi.com/registry/packages/oci/installation-configuration/)
- Use the local `oci-pulumi-state` profile in `~/.aws/credentials`. Its access key and secret come from an OCI Customer Secret Key. The profile needs to list, read, write, and delete the state and lock objects Pulumi uses in the target bucket. [Oracle's S3 compatibility API](https://docs.oracle.com/en-us/iaas/Content/Object/Tasks/s3compatibleapi.htm) · [Pulumi backend permissions](https://www.pulumi.com/docs/iac/operations/stack-management/using-a-diy-backend/#required-permissions)
- Use a fresh Bash or Zsh terminal. Start from the repository root and set up the Python environment if needed.

```sh
cd oci-modules
python3.12 -m venv venv
venv/bin/python -m pip install -r requirements.txt
```

## 2. Select an isolated prefix in the existing bucket

The example uses the `umassank` compartment from Case 7. Set `compartment_ocid` to the actual OCID if you deploy elsewhere. Save the generated backend URL so you can reopen this exact stack later. Generate a new prefix for each separate deployment. [Pulumi DIY backends and S3 prefixes](https://www.pulumi.com/docs/iac/operations/stack-management/using-a-diy-backend/)

```sh
set -o pipefail
umask 077

bucket='pulumi-oci-module-state'
region='us-ashburn-1'
namespace='apaccpt03'
compartment_ocid='ocid1.compartment.oc1..aaaaaaaawd7jz6ufcvyysydhncgzem3arqaculilraf23snujdrohbex47fq'
stack='module-oke-manual'
run_id="$(date -u +%Y%m%dT%H%M%SZ)"
prefix="pulumi-oke-evals/manual-$run_id"
run_dir="$PWD/../evals/oke/runs/manual-$run_id"
stack_config="$run_dir/Pulumi.$stack.yaml"
plan="$run_dir/preview-plan.json"

mkdir -p "$PWD/../evals/oke/runs"
mkdir "$run_dir"
cp ../evals/oke/fixtures/object-storage-state/deployment-input.yaml "$run_dir/deployment-input.yaml"

unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN
export AWS_PROFILE='oci-pulumi-state'
export PULUMI_BACKEND_URL="s3://${bucket}/${prefix}?region=${region}&endpoint=${namespace}.compat.objectstorage.${region}.oci.customer-oci.com&s3ForcePathStyle=true"
printf '%s\n' "$PULUMI_BACKEND_URL" > "$run_dir/backend-url.txt"

pulumi whoami --verbose
pulumi stack ls --json
```

Check that `Backend URL` names the expected bucket and prefix and that the fresh prefix has no stacks. `PULUMI_BACKEND_URL` selects the backend for commands in this terminal.

## 3. Initialize the stack and set its OKE configuration

Choose and retain the passphrase when Pulumi prompts. It is required for later operations on the stack. Edit the copied deployment YAML before preview if you need a different name or VCN address range.

```sh
pulumi stack init "$stack" --secrets-provider passphrase --no-select

pulumi config set oci:region "$region" \
  --stack "$stack" --config-file "$stack_config"
pulumi config set oci-reusable-modules:compartmentId "$compartment_ocid" \
  --stack "$stack" --config-file "$stack_config"
pulumi config set oci-reusable-modules:okeInputFile "$run_dir/deployment-input.yaml" \
  --stack "$stack" --config-file "$stack_config"
```

## 4. Preview and apply

Save the preview and review the planned resource changes. For a fresh deployment, expect creates for the OKE stack and its network resources. Confirm the region, compartment, private API, and one managed node pool. Apply the saved plan after reviewing it.

```sh
pulumi preview --stack "$stack" --config-file "$stack_config" \
  --diff --save-plan "$plan" --color never --suppress-progress \
  2>&1 | tee "$run_dir/pulumi-preview.txt"
```

```sh
pulumi up --stack "$stack" --config-file "$stack_config" \
  --plan "$plan" --yes --color never --suppress-progress --suppress-outputs \
  2>&1 | tee "$run_dir/pulumi-up.txt"
```

## 5. Read stack outputs and confirm the checkpoint

Capture JSON on stdout and SDK diagnostics on stderr. Check that OCI reports both the cluster and node pool as `ACTIVE`, the Kubernetes version matches the YAML, and the checkpoint listing includes a nonempty `$stack.json` object.

```sh
pulumi stack output --stack "$stack" --json --color never \
  > "$run_dir/pulumi-stack-output.json" \
  2> "$run_dir/pulumi-stack-output-stderr.txt"
cat "$run_dir/pulumi-stack-output.json"

cluster_id="$(venv/bin/python -c 'import json,sys; print(json.load(sys.stdin)["oke"]["cluster_id"])' < "$run_dir/pulumi-stack-output.json")"
node_pool_id="$(venv/bin/python -c 'import json,sys; print(json.load(sys.stdin)["oke"]["node_pool_ids"]["system"])' < "$run_dir/pulumi-stack-output.json")"

oci ce cluster get --cluster-id "$cluster_id" --region "$region" --output json \
  > "$run_dir/oci-cluster.json"
oci ce node-pool get --node-pool-id "$node_pool_id" --region "$region" --output json \
  > "$run_dir/oci-node-pool.json"
oci os object list --namespace-name "$namespace" --bucket-name "$bucket" \
  --region "$region" --prefix "$prefix/.pulumi/stacks/" --fields name,size --all \
  --output json | tee "$run_dir/checkpoint-objects.json"
```

## 6. Tear down a deployment when finished

Use the same backend URL, stack name, and stack settings file from deployment. If you have opened a new terminal, return to `oci-modules`, set `run_dir` to the original run directory, and restore the settings below.

```sh
set -o pipefail
unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN
export AWS_PROFILE='oci-pulumi-state'
export PULUMI_BACKEND_URL="$(cat "$run_dir/backend-url.txt")"
stack='module-oke-manual'
stack_config="$run_dir/Pulumi.$stack.yaml"
```

The module protects resources by default. Use `--ignore-protect` for this disposable stack and confirm the preview targets only the intended resources before applying the destroy.

```sh
pulumi whoami --verbose
pulumi destroy --stack "$stack" --config-file "$stack_config" \
  --ignore-protect --preview-only --color never
```

```sh
pulumi destroy --stack "$stack" --config-file "$stack_config" \
  --ignore-protect --yes --color never --suppress-progress --suppress-outputs \
  2>&1 | tee "$run_dir/pulumi-destroy.txt"
pulumi stack ls --json
```

Confirm the target stack shows `resourceCount: 0`. Keep the bucket and its checkpoint for the stack history.
