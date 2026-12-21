"""Verify an operator-deployed OCI Database with PostgreSQL stack."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import sys

from evals.oke.run_eval import Blocked, Run, copy_exhibits, now, one_run, require_id, save_json
from oci_modules import load_postgres_config


HERE = Path(__file__).resolve().parent
CASES = json.loads((HERE / "cases.json").read_text())
PROJECT = "PostgreSQL"


def network_snapshot(run, subnet_id, nsg_id):
    subnet = run.resource("subnet", "network", "subnet", "get", "--subnet-id", subnet_id)
    table = run.resource("route-table", "network", "route-table", "get", "--rt-id", subnet["route-table-id"])
    lists = {}
    for index, list_id in enumerate(sorted(subnet["security-list-ids"]), 1):
        lists[list_id] = run.resource(
            f"security-list-{index}", "network", "security-list", "get", "--security-list-id", list_id,
        )
    nsg = run.resource("nsg", "network", "nsg", "get", "--nsg-id", nsg_id)
    rules = run.resource("nsg-rules", "network", "nsg", "rules", "list", "--nsg-id", nsg_id, "--all")
    return {"subnet": subnet, "route_table": table, "security_lists": lists, "nsg": nsg,
            "nsg_rules": sorted(rules, key=lambda rule: rule["id"])}


def archive(run, source, label):
    target = run.directory / f"{label}{source.suffix}"
    shutil.copyfile(source, target)
    return {"filename": target.name, "sha256": sha256(target.read_bytes()).hexdigest()}


def references(run, *labels):
    return [command["file"] for command in run.record["commands"] if command["id"] in labels]


def _cli_keys(value):
    if isinstance(value, dict):
        return {re.sub(r"([a-z0-9])([A-Z])", r"\1-\2", key).lower(): _cli_keys(item)
                for key, item in value.items()}
    if isinstance(value, list):
        return [_cli_keys(item) for item in value]
    return value


def psql_db_query(run, label, db_id, *, connection=False):
    if not run.args.psql_raw_api:
        return run.resource(label, "psql", "connection-details" if connection else "db-system",
                            "get", "--db-system-id", db_id)
    path = f"/20220915/dbSystems/{db_id}"
    if connection:
        path += "/connectionDetails"
    endpoint = f"https://postgresql.{run.args.region}.oci.oraclecloud.com"
    return _cli_keys(run.resource(label, "raw-request", "--http-method", "GET", "--target-uri", endpoint + path))


def endpoints_checks(run, db, connection, expected):
    certificate = connection.get("ca-certificate")
    if not certificate:
        raise Blocked("OCI connection details did not include a CA certificate.")
    ca_path = run.directory / "db-ca.pem"
    ca_path.write_text(certificate + "\n", encoding="utf-8")

    for role, is_replica in (("primary", False), ("reader", True)):
        if is_replica and not expected["reader_endpoint"]:
            continue
        key = "reader-endpoint" if is_replica else "primary-db-endpoint"
        endpoint = connection.get(key)
        if not endpoint or not endpoint.get("fqdn") or not endpoint.get("port"):
            run.check(f"{role}-connection", "OCI reports an endpoint for this role.",
                      "No endpoint was returned.", False, evidence=references(run, "connection"))
            continue
        probe_id = f"{role}-probe"
        query = (
            "SELECT pg_is_in_recovery(), current_setting('server_version_num'), "
            "host(inet_client_addr()), inet_server_port(), "
            "(SELECT ssl FROM pg_stat_ssl WHERE pid = pg_backend_pid()), "
            "(SELECT setting FROM pg_settings WHERE name = 'log_min_duration_statement');"
        )
        try:
            observed = run.command(
                probe_id, ["psql", "-X", "-w", "-At", "-v", "ON_ERROR_STOP=1", "-c", query,
                           "-d", "postgres"],
                mode="text", timeout=30, env={
                    "PGHOST": endpoint["fqdn"], "PGPORT": str(endpoint["port"]),
                    "PGUSER": db["admin-username"], "PGSSLROOTCERT": str(ca_path),
                    "PGSSLMODE": "verify-full", "PGGSSENCMODE": "disable", "PGCONNECT_TIMEOUT": "10",
                },
            )
        except Blocked as error:
            run.check(f"{role}-connection", "Authenticated TLS query returns the expected database role.",
                      str(error), False, status="BLOCKED")
            continue

        recovery, version, source, port, ssl, duration = observed.strip().split("|")
        run.check(f"{role}-connection", f"PostgreSQL {expected['db_version']} with recovery={is_replica}.",
                  f"{endpoint['fqdn']}:{endpoint['port']} from {source} returned server_version_num={version}, "
                  f"recovery={recovery}, server port {port}, and ssl={ssl} using verify-full.",
                  ssl == "t" and recovery == ("t" if is_replica else "f")
                  and matches_db_version(f"{int(version) // 10000}.{int(version) % 10000}", expected["db_version"]),
                  evidence=references(run, "connection", probe_id))
        if "log_min_duration_statement_ms" in expected:
            run.compare("configuration-runtime", duration, expected["log_min_duration_statement_ms"],
                        evidence=references(run, probe_id))


def project_fields(actual, expected):
    """Select configured values from CLI output that may contain OCI-assigned fields."""
    if not isinstance(expected, dict) or not isinstance(actual, dict):
        return actual
    return {key: project_fields(actual.get(key), value) for key, value in expected.items()}


def terminal_scale_out(logs):
    entries = logs.get("items", []) if isinstance(logs, dict) else logs
    for entry in entries:
        message = entry.get("message") or ""
        _, separator, context = message.partition("Autoscaling context: ")
        if separator:
            try:
                details = json.loads(context)
            except json.JSONDecodeError:
                continue
            if details.get("phase") == "TERMINAL" and details.get("action") == "SCALE_OUT":
                return details
    return {}


def autoscaling_checks(run, db, db_id, expected):
    scaling = (db.get("management-policy") or {}).get("autoscaling-policy") or {}
    targets = scaling.get("targets") or []
    target = next((item for item in targets if item["scaling-target"] == "READ_REPLICAS"), {})
    run.compare("autoscaling-enabled", scaling.get("is-enabled"), True, references(run, "db-system"))
    run.compare("replica-bounds", target.get("capacity"), {
        "minimum-count": expected["minimum_count"], "maximum-count": expected["maximum_count"],
    }, references(run, "db-system"))
    by_name = {item["display-name"]: item for item in target.get("policies") or []}
    run.compare("policy-names", sorted(by_name), sorted(expected["policies"]), references(run, "db-system"))
    for key, wanted in expected["policies"].items():
        actual = by_name.get(key, {})
        if "rules" in wanted:
            actual = dict(actual, rules={rule["direction"]: rule for rule in actual.get("rules") or []})
        run.compare(f"policy-{key}", project_fields(actual, wanted), wanted, references(run, "db-system"))

    if not run.args.scale_work_request or run.args.scale_baseline is None:
        run.check("scale-out", "OCI added a read replica within the configured bounds.",
                  "Provide an OCI scale-out work request and the pre-scaling OCI DB snapshot.", False, status="BLOCKED")
    else:
        baseline = json.loads(run.args.scale_baseline.read_text(encoding="utf-8"))
        initial_count = baseline.get("instance-count")
        if baseline.get("id") != db_id or type(initial_count) is not int:
            raise Blocked("The pre-scaling observation must identify the selected DB and its instance count.")
        baseline_file = "manual-scale-baseline.json"
        save_json(run.directory / baseline_file, {"id": db_id, "instance-count": initial_count})
        request_id = require_id(run.args.scale_work_request, r"[a-z0-9]*workrequest")
        request = run.resource("scale-work-request", "psql", "work-request", "get", "--work-request-id", request_id)
        logs = run.resource("scale-work-request-logs", "psql", "work-request-log-entry", "list-work-request-logs",
                            "--work-request-id", request_id, "--all")
        count = db.get("instance-count")
        matching_db = any(item.get("identifier") == db_id for item in request.get("resources") or [])
        scale_out = terminal_scale_out(logs)
        work_status = request.get("status")
        log_summary = (
            f"OCI reports {scale_out.get('outcome')} for {scale_out.get('policyDisplayName')}, "
            f"replicas {scale_out.get('previousCapacity')} to {scale_out.get('resolvedCapacity')}."
            if scale_out else "OCI work-request logs lack a terminal SCALE_OUT event."
        )
        run.check("scale-out", "A successful OCI autoscaling work request for this DB increased replica count within bounds.",
                  f"Work request {request_id} reports {work_status}. "
                  f"DB instance count went from {initial_count} to {count}. {log_summary}",
                  matching_db and work_status == "SUCCEEDED" and scale_out.get("outcome") == "SUCCEEDED"
                  and scale_out.get("previousCapacity") == initial_count - 1
                  and scale_out.get("resolvedInstanceCount") == count
                  and isinstance(count, int) and max(initial_count + 1, expected["minimum_count"] + 1)
                  <= count <= expected["maximum_count"] + 1,
                  status="BLOCKED" if matching_db and work_status == "SUCCEEDED" and not scale_out else None,
                  evidence=[baseline_file, *references(run, "db-system", "scale-work-request", "scale-work-request-logs")])

    preview = run.command(
        "post-scale-preview", ["pulumi", "preview", "--refresh", "--diff", "--non-interactive", "--json",
                               "--stack", run.args.stack],
        mode="json", cwd=run.args.project, timeout=600, env={"PULUMI_ENABLE_STREAMING_JSON_PREVIEW": "false"},
    )
    changes = preview.get("changeSummary")
    if changes is None:
        raise Blocked("The refreshed Pulumi preview did not contain a change summary.")
    run.compare("post-scale-preview", {key: count for key, count in changes.items() if key != "same" and count}, {})


def matches_db_version(actual, expected):
    if not isinstance(actual, str):
        return False
    return actual == expected if "." in expected else actual.split(".", 1)[0] == expected


def matches_shape(db, expected):
    actual = (db.get("shape") or "").removeprefix("PostgreSQL.")
    expected = expected.removeprefix("PostgreSQL.")
    if actual == expected:
        return True
    fixed = re.fullmatch(r"(.+\.Flex)\.(\d+)\.(\d+)GB", expected)
    return bool(fixed and (
        actual, db.get("instance-ocpu-count"), db.get("instance-memory-size-in-gbs"),
    ) == (fixed[1], int(fixed[2]), int(fixed[3])))


def managed_iam_checks(run, db, outputs, snapshot, expected):
    if expected.get("iam_mode") != "managed":
        return
    policy_id = require_id(outputs.get("iam_policy_id"), "policy")
    policy = run.resource("autoscaling-iam", "iam", "policy", "get", "--policy-id", policy_id)
    evidence = references(run, "autoscaling-iam", "db-system", "subnet", "nsg")
    run.compare("autoscaling-iam-active", policy.get("lifecycle-state"), "ACTIVE", evidence)
    run.compare("autoscaling-iam-compartment", policy.get("compartment-id"),
                expected.get("policy_compartment_id", db["compartment-id"]), evidence)
    compartments = {db["compartment-id"], snapshot["subnet"]["compartment-id"], snapshot["nsg"]["compartment-id"]}
    condition = f"all {{request.principal.type = 'postgresqldbsystem', request.principal.id = '{db['id']}'}}"
    scopes = ["in tenancy" if compartment.startswith("ocid1.tenancy.") else f"in compartment id {compartment}"
              for compartment in sorted(compartments)]
    expected_statements = [f"Allow any-user to manage virtual-network-family {scope} where {condition}"
                           for scope in scopes]
    run.compare("autoscaling-iam-statements", sorted(policy.get("statements") or []),
                sorted(expected_statements), evidence)


def live_checks(run, expected):
    outputs = run.command("stack-outputs", ["pulumi", "stack", "output", "postgres", "--json",
                                           "--stack", run.args.stack], cwd=run.args.project)
    db_id = require_id(outputs.get("db_system_id"), "postgresqldbsystem")
    db = psql_db_query(run, "db-system", db_id)
    run.record["db_system_id"] = db_id
    network = db.get("network-details") or {}
    db_evidence = references(run, "db-system")
    run.check("db-version", f"PostgreSQL version {expected['db_version']}.",
              f"OCI reports {db.get('db-version')}.",
              matches_db_version(db.get("db-version"), expected["db_version"]), evidence=db_evidence)
    run.check("shape", f"OCI PostgreSQL shape {expected['shape']}.",
              f"OCI reports {db.get('shape')} with {db.get('instance-ocpu-count')} OCPUs and "
              f"{db.get('instance-memory-size-in-gbs')} GB of memory.",
              matches_shape(db, expected["shape"]), evidence=db_evidence)
    db_checks = {"lifecycle-state": "ACTIVE"}
    if "instance_count" in expected:
        db_checks["instance-count"] = expected["instance_count"]
    for field, wanted in db_checks.items():
        run.compare(field, db.get(field), wanted, references(run, "db-system"))
    run.compare("reader-enabled", network.get("is-reader-endpoint-enabled", False), expected["reader_endpoint"],
                references(run, "db-system"))
    if "backup_policy" in expected:
        actual = (db.get("management-policy") or {}).get("backup-policy") or {}
        run.compare("backup-policy", project_fields(actual, expected["backup_policy"]), expected["backup_policy"],
                    references(run, "db-system"))

    subnet_id = require_id(outputs.get("subnet_id"), "subnet")
    nsg_id = require_id(outputs.get("nsg_ids", {}).get("database"), "networksecuritygroup")
    run.compare("subnet-attachment", network.get("subnet-id"), expected.get("subnet_id", subnet_id),
                references(run, "db-system", "stack-outputs"))
    run.compare("nsg-attachment", sorted(network.get("nsg-ids") or []), [expected.get("nsg_id", nsg_id)],
                references(run, "db-system", "stack-outputs"))
    snapshot = network_snapshot(run, subnet_id, nsg_id)
    subnet = snapshot["subnet"]
    run.check("private-subnet", "Subnet prohibits public IP allocation or direct internet ingress.",
              f"prohibit-public-ip-on-vnic={subnet.get('prohibit-public-ip-on-vnic')}, "
              f"prohibit-internet-ingress={subnet.get('prohibit-internet-ingress')}.",
              bool(subnet.get("prohibit-public-ip-on-vnic") or subnet.get("prohibit-internet-ingress")),
              evidence=references(run, "subnet"))
    if "subnet_cidr" in expected:
        run.compare("subnet-cidr", subnet.get("cidr-block"), expected["subnet_cidr"], references(run, "subnet"))
        ingress = [
            {"source": rule.get("source"), "source_type": rule.get("source-type"),
             "stateless": rule.get("is-stateless"), "ports": (rule.get("tcp-options") or {}).get("destination-port-range")}
            for rule in snapshot["nsg_rules"] if rule.get("direction") == "INGRESS"
        ]
        run.compare("nsg-ingress", ingress, [{"source": expected["client_cidr"], "source_type": "CIDR_BLOCK",
                    "stateless": False, "ports": {"min": 5432, "max": 5432}}], references(run, "nsg-rules"))

    if run.args.case == "existing-private-network":
        if run.args.baseline is None:
            run.check("existing-network-unchanged", "Existing subnet, route table, security lists, and NSG are preserved.",
                      "Pre-deployment baseline evidence was missing.", False, status="BLOCKED")
        else:
            before = json.loads(run.args.baseline.read_text())
            archive(run, run.args.baseline, "manual-network-baseline")
            run.compare("existing-network-unchanged", sorted(key for key in snapshot if snapshot[key] != before.get(key)),
                        [], ["manual-network-baseline.json", *references(
                            run, "subnet", "route-table", "nsg", "nsg-rules",
                            *(command["id"] for command in run.record["commands"] if command["id"].startswith("security-list-")),
                        )])

    connection = psql_db_query(run, "connection", db_id, connection=True)
    try:
        endpoints_checks(run, db, connection, expected)
    except Blocked as error:
        run.check("tls-probe", "OCI connection details support a verified TLS probe.", str(error), False, status="BLOCKED")
    if run.args.case == "native-replica-autoscaling":
        autoscaling_checks(run, db, db_id, expected)
        managed_iam_checks(run, db, outputs, snapshot, expected)


def add_exhibits(run, manifest):
    if not manifest:
        return
    checks = {check["id"]: check for check in run.record["checks"]}
    for key, item in json.loads(manifest.read_text()).items():
        if key not in checks:
            raise Blocked(f"Evidence manifest references unknown check {key!r}.")
        files, images = copy_exhibits(run, manifest.parent, key, item)
        checks[key]["evidence"].extend(files)
        checks[key]["screenshots"].extend(images)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=CASES, required=True)
    parser.add_argument("--region", required=True)
    parser.add_argument("--profile")
    parser.add_argument("--psql-raw-api", action="store_true",
                        help="Use the commercial realm OCI API directly for DB and connection details")
    parser.add_argument("--project", type=Path, default=HERE.parents[1] / "examples" / "postgres")
    parser.add_argument("--stack")
    parser.add_argument("--deployment", type=Path)
    parser.add_argument("--expected", type=Path, required=True)
    parser.add_argument("--runs", type=Path, default=HERE / "runs")
    parser.add_argument("--capture-baseline", action="store_true")
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--evidence-manifest", type=Path)
    parser.add_argument("--scale-work-request")
    parser.add_argument("--scale-baseline", type=Path)
    parser.add_argument("--wait-lock", action="store_true")
    args = parser.parse_args()
    if args.psql_raw_api and not re.fullmatch(r"[a-z0-9-]+", args.region):
        parser.error("--region must be an OCI region name")
    if args.capture_baseline and args.case != "existing-private-network":
        parser.error("--capture-baseline applies to existing-private-network")
    if not args.capture_baseline and not (args.stack and args.deployment):
        parser.error("--stack and --deployment are required for post-deployment checks")

    try:
        with one_run(HERE / "runs" / ".lock", args.wait_lock, project=PROJECT):
            directory = args.runs / f"{now():%Y%m%dT%H%M%S%fZ}-{args.case}"
            directory.mkdir(parents=True, mode=0o700)
            run = Run(args, directory, CASES[args.case]["description"])
            try:
                expected = json.loads(args.expected.read_text(encoding="utf-8"))
                run.record["expectations"] = archive(run, args.expected, "expected")
                if args.capture_baseline:
                    subnet_id = require_id(expected.get("subnet_id"), "subnet")
                    nsg_id = require_id(expected.get("nsg_id"), "networksecuritygroup")
                    save_json(directory / "network-baseline.json", network_snapshot(run, subnet_id, nsg_id))
                    print(directory / "network-baseline.json")
                    return 0

                load_postgres_config(args.deployment)
                run.record["deployment_input"] = archive(run, args.deployment, "deployment")
                live_checks(run, expected)
                add_exhibits(run, args.evidence_manifest)
            except (Blocked, OSError, ValueError, TypeError, KeyError) as error:
                run.check("prerequisites", "Required inputs, tools and evidence are available.",
                          str(error) if isinstance(error, Blocked) else type(error).__name__,
                          False, status="BLOCKED")

            status = run.finish(project=PROJECT)
            print(f"{status} {directory}")
            return {"PASS": 0, "FAIL": 1, "BLOCKED": 2}[status]
    except Blocked as error:
        print(str(error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
