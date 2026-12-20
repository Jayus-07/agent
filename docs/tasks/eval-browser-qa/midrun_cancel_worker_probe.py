"""Isolated Celery/Redis cancellation probe. Never use on a shared network."""
import asyncio
import os
import sys
import time
import uuid
from urllib.parse import urlsplit

import psycopg2
import redis
from psycopg2.extras import Json

TENANT = "default"
DIGEST = "a" * 64
TRACE = "qa-midcancel-synthetic-case-1"
MODULE = "rag"


def require_isolation():
    host = os.environ["PGHOST"]
    r = urlsplit(os.environ["REDIS_URL"])
    assert host.startswith("agent-eval-midcancel-") and host.endswith("-db")
    assert r.hostname == host.removesuffix("-db") + "-redis", r.hostname
    assert os.environ["OBS_DB_PGDATABASE"] == "agent_memory"
    return redis.Redis.from_url(os.environ["REDIS_URL"], decode_responses=True)


def key(run, suffix):
    return f"qa-midcancel:{run}:{suffix}"


def start_worker():
    bus = require_isolation()
    from backend.evaluation import corpus_snapshots, managed_execution, managed_tasks
    from backend.evaluation.models import EvalResult
    from backend.evaluation_v2 import runner, runtime_environment
    from backend.workers.agent_worker import celery_app

    def execute_binding(binding, actor, *, run_id, boundary, evaluation_mode, **_options):
        assert (binding, evaluation_mode) == ("isolated-synthetic-binding", "offline")
        assert actor.startswith("user:")
        case_1, case_2 = bus.lrange(key(run_id, "fixture"), 0, -1)
        boundary(case_1)
        observer = managed_tasks.case_result_observer.get()
        assert observer is not None
        sample = EvalResult(case_id=case_1, module=MODULE, status="pass", expected={},
                            actual={"trace_id": TRACE}, metrics={"recall@5": 1})
        observer(run_id, sample, False)
        bus.rpush(key(run_id, "ready"), case_1)
        assert bus.blpop(key(run_id, "release"), timeout=int(os.getenv('QA_CASE_WAIT_SECONDS', '45'))) is not None, "test release timed out"
        boundary(case_2)  # This is solely the unchanged managed TaskService boundary.
        bus.set(key(run_id, "case2_started"), "1")
        raise AssertionError("case 2 ran after explicit cancellation acknowledgement")

    # Only substitute dependency/artifact setup and fixture evaluation, not task, auth,
    # boundaries, API, Redis cancellation, result writer, Celery, or transactions.
    corpus_snapshots.load = lambda identifier: (
        {"kb_id": "qa-midcancel-kb", "content_hash": DIGEST}
        if identifier == "qa-midcancel" else None
    )
    runtime_environment.assert_runtime_environment = lambda _: None
    runner._refresh_model_registry = lambda: None
    runner._legacy_dataset = lambda *_: "isolated-synthetic-binding"
    managed_execution.execute_binding = execute_binding
    celery_app.worker_main(["worker", "--loglevel=warning", "-Q", "report", "--concurrency=1",
                     "-n", "qa-midcancel@%h"])


def seed(browser=False):
    values = [str(uuid.uuid4()) for _ in range(8)]
    ds, dv, suite, sv, corpus, run, c1, c2 = values
    conn = psycopg2.connect(host=os.environ["PGHOST"], dbname=os.environ["OBS_DB_PGDATABASE"],
                           user="postgres", password=os.environ["PGPASSWORD"])
    with conn, conn.cursor() as c:
        if browser:
            from backend.security.local_jwt import hash_password
            password_hash = hash_password(os.environ["QA_BROWSER_SEED"])
        else:
            password_hash = "unused-synthetic-hash"
        c.execute("""INSERT INTO auth.users (username,password_hash,tenant_id,role)
                   VALUES ('qa-midcancel-admin',%s,%s,'super_admin') RETURNING id""", (password_hash, TENANT))
        actor = f"user:{c.fetchone()[0]}"
        c.execute("""INSERT INTO evaluation_v2.eval_datasets
                  (dataset_id,tenant_id,dataset_key,name,owner_user_id) VALUES (%s,%s,'qa-midcancel','QA',%s)""",
                  (ds, TENANT, actor))
        c.execute("""INSERT INTO evaluation_v2.eval_dataset_versions
                  (dataset_version_id,tenant_id,dataset_id,version,content_hash,manifest_json)
                  VALUES (%s,%s,%s,'1.0.0',%s,'{}')""", (dv, TENANT, ds, DIGEST))
        for ordinal, case in enumerate([c1, c2]):
            c.execute("""INSERT INTO evaluation_v2.eval_cases (case_id,tenant_id,source_kind,created_by)
                         VALUES (%s,%s,'manual',%s)""", (case, TENANT, actor))
            c.execute("""INSERT INTO evaluation_v2.eval_case_revisions
                         (tenant_id,case_id,revision,input_json,expected_json,content_hash,verified_by)
                         VALUES (%s,%s,1,'{}','{}',%s,%s)""", (TENANT, case, DIGEST, actor))
            c.execute("""INSERT INTO evaluation_v2.eval_dataset_items
                         (tenant_id,dataset_version_id,case_id,case_revision,ordinal)
                         VALUES (%s,%s,%s,1,%s)""", (TENANT, dv, case, ordinal))
        c.execute("""UPDATE evaluation_v2.eval_dataset_versions
                  SET status='published',published_by=%s,published_at=now() WHERE dataset_version_id=%s""", (actor, dv))
        c.execute("""INSERT INTO evaluation_v2.eval_suites
                  (suite_id,tenant_id,suite_key,name,module,created_by) VALUES (%s,%s,'qa-midcancel','QA','rag',%s)""",
                  (suite, TENANT, actor))
        c.execute("""INSERT INTO evaluation_v2.eval_suite_versions
                  (suite_version_id,tenant_id,suite_id,version,dataset_version_id,minimum_valid_samples,
                   snapshot_hash,status,published_by,published_at)
                  VALUES (%s,%s,%s,'1.0.0',%s,1,%s,'published',%s,now())""", (sv, TENANT, suite, dv, DIGEST, actor))
        c.execute("""INSERT INTO evaluation_v2.eval_corpus_snapshots
                  (corpus_snapshot_id,tenant_id,kb_id,index_generation,permissions_digest,content_hash,artifact_uri,captured_by)
                  VALUES (%s,%s,'qa-midcancel-kb','none',%s,%s,'rag-snapshot:qa-midcancel',%s)""",
                  (corpus, TENANT, DIGEST, DIGEST, actor))
        snapshot = {"suite_hash": DIGEST, "dataset_hash": DIGEST, "evaluation_mode": "offline",
                    "cases": [{"case_id": case, "case_revision": 1, "content_hash": DIGEST} for case in (c1, c2)]}
        c.execute("""INSERT INTO evaluation_v2.eval_runs
                  (run_id,tenant_id,suite_version_id,corpus_snapshot_id,request_id,job_status,snapshot_json,env_hash,total_cases,created_by)
                  VALUES (%s,%s,%s,%s,'qa-midcancel-worker','queued',%s,%s,2,%s)""",
                  (run, TENANT, sv, corpus, Json(snapshot), DIGEST, actor))
    conn.close()
    return actor, run, c1, c2


def controller(browser=False):
    bus = require_isolation()
    from backend.app.api.deps import OperatorIdentity
    from backend.app.api.identity import Identity
    from backend.app.api.routes.evaluation_subroutes.runs import cancel_eval_run
    from backend.evaluation.managed_tasks import submit_v2_run
    from backend.evaluation_v2 import repository
    from backend.evaluation_v2.repositories.base import _real_transaction
    from backend.services import task_service

    actor, run_id, case1, case2 = seed(browser)
    bus.rpush(key(run_id, "fixture"), case1, case2)
    if browser:
        print(f"BROWSER_LOGIN_READY run={run_id} prearm_ttl=420", flush=True)
        assert bus.blpop(key(run_id, "arm"), timeout=420) is not None, "browser pre-arm timed out"
    submit_v2_run(run_id, actor)

    first = bus.blpop(key(run_id, "ready"), timeout=45)
    if first is None:
        task = task_service.get_task(run_id)
        state = repository.get_run(TENANT, run_id)["job_status"]
        raise AssertionError(f"worker never observed case 1; task={task.status.value} run={state}")
    assert first[1] == case1
    assert task_service.get_task(run_id).status.value == "RUNNING"
    assert repository.get_run(TENANT, run_id)["job_status"] == "running"
    print("REAL_WORKER_SYNTHETIC_FIRST_OBSERVED", run_id, case1, flush=True)
    if browser:
        from backend.tasks.task_manager import is_cancel_requested

        print(f"BROWSER_READY run={run_id}", flush=True)
        ttl = time.monotonic() + 170
        while time.monotonic() < ttl and not is_cancel_requested(run_id):
            time.sleep(0.25)
        assert time.monotonic() < ttl, "browser did not send a product cancellation signal"
        print("BROWSER_PRODUCT_CANCEL_FLAG_OBSERVED", flush=True)
        # Preserve an observable acceptance-vs-terminal interval after the browser writes.
        time.sleep(8)
    else:
        reply = asyncio.run(cancel_eval_run(
            uuid.UUID(run_id), identity=Identity(user_id=actor.removeprefix("user:"), tenant_id=TENANT),
            actor=OperatorIdentity(role="super_admin", actor=actor),
        ))
        assert reply["accepted"] is True and reply["job_status"] == "running", reply
        print("PRODUCT_CANCEL_HANDLER_ACCEPTED_NOT_TERMINAL", flush=True)
    bus.rpush(key(run_id, "release"), "1")

    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if task_service.get_task(run_id).status.value == "CANCELLED":
            break
        time.sleep(0.25)
    else:
        raise AssertionError("real worker task did not become CANCELLED")
    assert not bus.exists(key(run_id, "case2_started"))
    stored = repository.get_run(TENANT, run_id)
    assert (stored["job_status"], stored["total_cases"], stored["completed_cases"],
            stored["passed_cases"], stored["gate_verdict"]) == ("cancelled", 2, 1, 1, "INVALID"), stored
    with _real_transaction(TENANT) as (_, cursor):
        cursor.execute("""SELECT case_id,result_status,trace_id,actual_artifact_uri
                          FROM evaluation_v2.eval_case_results WHERE run_id=%s""", (run_id,))
        assert [(str(row["case_id"]), row["result_status"], row["trace_id"], row["actual_artifact_uri"])
                for row in cursor.fetchall()] == [(case1, "pass", TRACE, "")]
    print("REAL_WORKER_CANCEL_CONTINUATION_OK", f"run={run_id} case={case1} trace={TRACE}",
          "task=CANCELLED run=cancelled count=1/2 extra_case_started=0 overall_quality=none", flush=True)


if __name__ == "__main__":
    {"worker": start_worker, "controller": controller, "browser": lambda: controller(True)}[sys.argv[1]]()



