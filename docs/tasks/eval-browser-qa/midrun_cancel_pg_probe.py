"""Opt-in probe: run only in the disposable mid-run-cancel Docker network."""
import os
import uuid

import psycopg2
from psycopg2.extras import Json

from backend.evaluation_v2.repositories import gates
from backend.evaluation_v2.repositories.base import _real_transaction

TENANT, ACTOR = "default", "user:qa-midrun"
HASH = "a" * 64
TRACE = "qa-midrun-beijing-case-1"
IDS = [str(uuid.uuid4()) for _ in range(7)]
DATASET, VERSION, SUITE, SUITE_VERSION, RUN, CASE1, CASE2 = IDS


def main():
    host = os.environ["PGHOST"]
    db = os.environ["OBS_DB_PGDATABASE"]
    assert host.startswith("agent-eval-midcancel-") and host.endswith("-db")
    assert db == "agent_memory"
    connect = psycopg2.connect(host=host, dbname=db, user="postgres", password=os.environ["PGPASSWORD"])
    with connect, connect.cursor() as c:
        c.execute("SELECT current_database()")
        assert c.fetchone()[0] == db
        c.execute("""INSERT INTO evaluation_v2.eval_datasets
                  (dataset_id,tenant_id,dataset_key,name,owner_user_id)
                  VALUES (%s,%s,'midcancel-fixture','Midrun fixture',%s)""", (DATASET, TENANT, ACTOR))
        c.execute("""INSERT INTO evaluation_v2.eval_dataset_versions
                  (dataset_version_id,tenant_id,dataset_id,version,content_hash,manifest_json)
                  VALUES (%s,%s,%s,'1.0.0',%s,'{}')""", (VERSION, TENANT, DATASET, HASH))
        c.execute("""INSERT INTO evaluation_v2.eval_suites
                  (suite_id,tenant_id,suite_key,name,module,created_by)
                  VALUES (%s,%s,'midcancel-fixture','Midrun fixture','rag',%s)""", (SUITE, TENANT, ACTOR))
        c.execute("""INSERT INTO evaluation_v2.eval_suite_versions
                  (suite_version_id,tenant_id,suite_id,version,dataset_version_id,minimum_valid_samples,snapshot_hash)
                  VALUES (%s,%s,%s,'1.0.0',%s,1,%s)""", (SUITE_VERSION, TENANT, SUITE, VERSION, HASH))
        for case in (CASE1, CASE2):
            c.execute("""INSERT INTO evaluation_v2.eval_cases (case_id,tenant_id,source_kind,created_by)
                      VALUES (%s,%s,'manual',%s)""", (case, TENANT, ACTOR))
        c.execute("""INSERT INTO evaluation_v2.eval_case_revisions
                  (tenant_id,case_id,revision,input_json,expected_json,content_hash,verified_by)
                  VALUES (%s,%s,1,'{}','{}',%s,%s)""", (TENANT, CASE1, HASH, ACTOR))
        refs = {"cases": [{"case_id": k, "case_revision": 1} for k in (CASE1, CASE2)]}
        c.execute("""INSERT INTO evaluation_v2.eval_runs
                  (run_id,tenant_id,suite_version_id,request_id,job_status,snapshot_json,env_hash,total_cases,created_by)
                  VALUES (%s,%s,%s,'qa-midrun-fixture','running',%s,%s,2,%s)""",
                  (RUN, TENANT, SUITE_VERSION, Json(refs), HASH, ACTOR))
    connect.close()

    case1 = {"case_id": CASE1, "status": "pass", "trace_id": TRACE, "scores": {"recall@5": 1}}
    case2_missing_revision = {"case_id": CASE2, "status": "pass", "trace_id": "must-not-persist"}
    args = {"status": "cancelled", "invalid_reason": "cancelled", "policy_hash": HASH,
            "verdict": "INVALID", "reasons": [{"code": "cancelled"}]}
    try:
        gates.terminate_run_with_gate(TENANT, ACTOR, RUN, partial_results=[case1, case2_missing_revision], **args)
    except psycopg2.errors.ForeignKeyViolation:
        pass
    else:
        raise AssertionError("100% isolated FK rollback fixture unexpectedly succeeded")
    with _real_transaction(TENANT) as (_, c):
        c.execute("SELECT job_status, completed_cases, gate_verdict FROM evaluation_v2.eval_runs WHERE run_id = %s", (RUN,))
        assert dict(c.fetchone()) == {"job_status": "running", "completed_cases": 0, "gate_verdict": None}
        for table in ("eval_case_results", "eval_gate_decisions"):
            c.execute(f"SELECT count(*) AS n FROM evaluation_v2.{table} WHERE run_id = %s", (RUN,))
            assert c.fetchone()["n"] == 0
    print("REAL_PG_FK_ROLLBACK_OK first_insert_rolled_back=true no_gate=true running=true")

    first = gates.terminate_run_with_gate(TENANT, ACTOR, RUN, partial_results=[case1], **args)
    repeated = gates.terminate_run_with_gate(TENANT, ACTOR, RUN, partial_results=[case1], **args)
    assert repeated["decision_id"] == first["decision_id"]
    with _real_transaction(TENANT) as (_, c):
        c.execute("SELECT job_status, total_cases, completed_cases, passed_cases, gate_verdict, invalid_reason FROM evaluation_v2.eval_runs WHERE run_id = %s", (RUN,))
        assert dict(c.fetchone()) == {"job_status": "cancelled", "total_cases": 2, "completed_cases": 1,
                                     "passed_cases": 1, "gate_verdict": "INVALID", "invalid_reason": "cancelled"}
        c.execute("SELECT case_id, case_revision, result_status, trace_id, actual_artifact_uri FROM evaluation_v2.eval_case_results WHERE run_id = %s", (RUN,))
        observed = [{**dict(item), "case_id": str(item["case_id"])} for item in c.fetchall()]
        assert observed == [
            {"case_id": CASE1, "case_revision": 1, "result_status": "pass",
             "trace_id": TRACE, "actual_artifact_uri": ""}
        ]
        c.execute("SELECT verdict FROM evaluation_v2.eval_gate_decisions WHERE run_id = %s", (RUN,))
        assert [item["verdict"] for item in c.fetchall()] == ["INVALID"]

    with _real_transaction("qa-another-tenant") as (_, c):
        c.execute("SELECT 1 FROM evaluation_v2.eval_case_results WHERE run_id = %s", (RUN,))
        assert not c.fetchall()
    print("REAL_PG_CANCEL_PERSIST_OK", f"run={RUN} case={CASE1} synthetic_trace={TRACE}",
          "status=cancelled counts=1/2 passed=1 gate=INVALID duplicates=0 cross_tenant_rows=0")


if __name__ == "__main__":
    main()



