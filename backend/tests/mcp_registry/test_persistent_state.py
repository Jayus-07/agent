"""真实 PostgreSQL 中验证 MCP 确认与写操作幂等能跨 Store 实例恢复。"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Barrier

import pytest

from backend.config.database import BUSINESS_DB_CONFIG, MEMORY_DB_CONFIG

pytestmark = pytest.mark.skipif(
    os.getenv("MCP_PERSISTENCE_TEST") != "1",
    reason="只在显式启用且指向隔离测试库时运行",
)


def _require_local_test_databases() -> None:
    for label, config in (
        ("business", BUSINESS_DB_CONFIG),
        ("memory", MEMORY_DB_CONFIG),
    ):
        if config["host"] not in {"localhost", "127.0.0.1", "::1"}:
            pytest.fail(f"拒绝连接非本机 {label} 数据库")
        if not str(config["dbname"]).endswith("_test"):
            pytest.fail(f"拒绝向非测试 {label} 数据库写入")


def test_user_confirmation_survives_new_postgres_store(monkeypatch):
    _require_local_test_databases()

    from backend.core.tool_governance.models import OperationPreview
    from backend.security import tool_approval

    request_id = uuid.uuid4().hex
    args_hash = hashlib.sha256(request_id.encode("utf-8")).hexdigest()
    preview = OperationPreview(
        confirmation_id=request_id,
        capability="mcp.dynamic.persistence_probe",
        operation="update",
        reason="验证持久确认",
        target={"probe_id": request_id},
        impact={"irreversible": False},
        preview={"arguments": {"action": "update", "probe_id": request_id}},
        args_hash=args_hash,
        expires_at=time.time() + 300,
        tool_spec_version=1,
    )
    tenant_id = f"mcp-persistence-{request_id}"
    user_id = f"mcp-persistence-{request_id}"
    store_one = tool_approval._PgApprovalStore()
    store_two = None
    monkeypatch.setattr(tool_approval, "_store", store_one)
    monkeypatch.setattr(tool_approval, "_store_degraded", False)

    try:
        prepared = tool_approval.prepare_user_confirmation(
            preview, user_id=user_id, tenant_id=tenant_id,
        )
        assert prepared.confirmation_id == request_id
        assert tool_approval.confirm_user_request(
            request_id, user_id=user_id, tenant_id=tenant_id,
        ) is not None

        # 新连接池模拟另一个 Worker 读取同一持久状态。
        store_two = tool_approval._PgApprovalStore()
        monkeypatch.setattr(tool_approval, "_store", store_two)
        assert tool_approval.is_user_confirmation_approved(
            request_id, args_hash, user_id=user_id, tenant_id=tenant_id,
        ) is True

        # 两个独立 Worker 同时消费同一确认，只允许一个进入副作用执行链。
        barrier = Barrier(2)

        def consume(store):
            barrier.wait(timeout=10)
            return store.consume_user_confirmation(
                request_id, args_hash, user_id, tenant_id,
            )

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [
                executor.submit(consume, store)
                for store in (store_one, store_two)
            ]
            results = [future.result(timeout=15) for future in futures]
        assert sorted(results) == [False, True]
        assert tool_approval.consume_user_confirmation(
            request_id, args_hash, user_id=user_id, tenant_id=tenant_id,
        ) is False
    finally:
        active_store = store_two or store_one
        try:
            with active_store._cursor() as cur:
                cur.execute(
                    "DELETE FROM ai.tool_approval_requests WHERE id = %s",
                    (request_id,),
                )
        finally:
            store_one._pool.close()
            if store_two is not None:
                store_two._pool.close()


def test_idempotency_ledger_replays_across_independent_store_instances():
    _require_local_test_databases()

    from backend.shared import idempotency

    client_key = f"mcp-persistence-{uuid.uuid4().hex}"
    key = idempotency.IdempotencyKey(
        tenant_id=f"mcp-persistence-{uuid.uuid4().hex}",
        actor_id="mcp-persistence-test-user",
        operation="mcp.persistence_probe.update",
        client_key=client_key,
    )
    payload = {"action": "update", "resource_id": uuid.uuid4().hex}
    first_worker = idempotency.PostgresIdempotencyLedgerStore(
        lease_seconds=60, owner_execution_id="worker-a",
    )
    second_worker = idempotency.PostgresIdempotencyLedgerStore(
        lease_seconds=60, owner_execution_id="worker-b",
    )

    try:
        first_claim = first_worker.claim(key, payload)
        assert first_claim.status == idempotency.ClaimStatus.NEW

        duplicate_claim = second_worker.claim(key, payload)
        assert duplicate_claim.status == idempotency.ClaimStatus.RUNNING

        first_worker.complete(
            first_claim.lease_id, {"status": "updated"}, key=key,
        )
        replay = second_worker.claim(key, payload)
        assert replay.status == idempotency.ClaimStatus.SUCCEEDED
        assert replay.result == {"status": "updated"}

        changed_payload = {**payload, "action": "delete"}
        conflict = second_worker.claim(key, changed_payload)
        assert conflict.status == idempotency.ClaimStatus.CONFLICT
        assert conflict.error_code == "IDEMPOTENCY_CONFLICT"
    finally:
        with idempotency._default_memory_ledger_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """DELETE FROM ai.idempotency_records
                       WHERE tenant_id = %s AND actor_id = %s
                         AND operation = %s AND client_key = %s""",
                    (key.tenant_id, key.actor_id, key.operation, key.client_key),
                )
            conn.commit()


def test_result_reference_survives_new_process_and_enforces_owner():
    """一个进程创建的大结果引用可由另一进程读取，且仍按用户/租户拒绝。"""
    _require_local_test_databases()

    from backend.orchestration import result_refs

    payload = {
        "rows": [{"id": index, "value": f"row-{index}"} for index in range(30)],
    }
    tenant_id = f"mcp-ref-{uuid.uuid4().hex}"
    user_id = f"mcp-ref-{uuid.uuid4().hex}"
    reference = result_refs.maybe_offload(
        payload,
        capability="mcp.protocol.result.persistence_probe",
        tenant_id=tenant_id,
        user_id=user_id,
        threshold_bytes=1,
    )
    assert result_refs.is_result_ref(reference)
    ref_id = result_refs.ref_id_of(reference)

    child_code = """
import json
import sys
from backend.orchestration.result_refs import resolve_ref

ref_id, tenant_id, user_id = sys.argv[1:4]
payload = resolve_ref(ref_id, tenant_id, user_id, require_user_match=True)
print("__MCP_RESULT__" + json.dumps(
    payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
))
for requested_tenant, requested_user in (
    (tenant_id, "another-user"),
    ("another-tenant", user_id),
):
    try:
        resolve_ref(
            ref_id, requested_tenant, requested_user, require_user_match=True,
        )
    except PermissionError:
        print("__MCP_DENIED__")
    else:
        raise SystemExit(2)
"""
    try:
        child_env = os.environ.copy()
        child_env["PYTHONIOENCODING"] = "utf-8"
        result = subprocess.run(
            [sys.executable, "-c", child_code, ref_id, tenant_id, user_id],
            cwd=Path(__file__).resolve().parents[3],
            env=child_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )
        assert result.returncode == 0, "新进程读取 MCP 结果引用失败"
        result_lines = [
            line.removeprefix("__MCP_RESULT__")
            for line in result.stdout.splitlines()
            if line.startswith("__MCP_RESULT__")
        ]
        denied_count = result.stdout.splitlines().count("__MCP_DENIED__")
        assert len(result_lines) == 1
        assert json.loads(result_lines[0]) == payload
        assert denied_count == 2
    finally:
        with result_refs._memory_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM ai.task_result_refs WHERE id = %s",
                    (ref_id,),
                )


def test_task_delegated_credential_refreshes_and_clears_at_terminal():
    """加密任务凭证可跨进程读取、所有者恢复时更新并在终态清除。"""
    _require_local_test_databases()

    from backend.models.task import TaskStatus
    from backend.services import task_service

    task_id = str(uuid.uuid4())
    expired_task_id = str(uuid.uuid4())
    non_agent_task_id = str(uuid.uuid4())
    success_task_id = str(uuid.uuid4())
    cancelled_task_id = str(uuid.uuid4())
    task_ids = [
        task_id,
        expired_task_id,
        non_agent_task_id,
        success_task_id,
        cancelled_task_id,
    ]
    user_id = f"mcp-task-delegation-{uuid.uuid4().hex}"
    tenant_id = f"mcp-task-tenant-{uuid.uuid4().hex}"
    try:
        task_service.create_task(
            user_id,
            "delegation persistence probe",
            tenant_id=tenant_id,
            biz_type="agent_chat_long",
            extra_input={"product_id": "agent"},
            task_id=task_id,
        )
        task_service.store_task_delegated_credential(
            task_id,
            user_id,
            tenant_id,
            "enc:encrypted-probe",
            datetime.now(timezone.utc) + timedelta(minutes=5),
        )
        with pytest.raises(LookupError):
            task_service.store_task_delegated_credential(
                task_id,
                f"{user_id}-other",
                tenant_id,
                "enc:wrong-user",
                datetime.now(timezone.utc) + timedelta(minutes=5),
            )
        with pytest.raises(LookupError):
            task_service.store_task_delegated_credential(
                task_id,
                user_id,
                f"{tenant_id}-other",
                "enc:wrong-tenant",
                datetime.now(timezone.utc) + timedelta(minutes=5),
            )

        task_service.create_task(
            user_id,
            "non-Agent task delegation rejection probe",
            tenant_id=tenant_id,
            graph_name="rag_index",
            biz_type="rag_index",
            extra_input={"product_id": "agent"},
            task_id=non_agent_task_id,
        )
        with pytest.raises(LookupError):
            task_service.store_task_delegated_credential(
                non_agent_task_id,
                user_id,
                tenant_id,
                "enc:non-agent-probe",
                datetime.now(timezone.utc) + timedelta(minutes=5),
            )

        task_service.create_task(
            user_id,
            "expired delegation cleanup probe",
            tenant_id=tenant_id,
            biz_type="agent_chat_long",
            extra_input={"product_id": "agent"},
            task_id=expired_task_id,
        )
        task_service.store_task_delegated_credential(
            expired_task_id,
            user_id,
            tenant_id,
            "enc:expired-probe",
            datetime.now(timezone.utc) - timedelta(minutes=1),
        )
        assert task_service.cleanup_expired_task_delegated_credentials() >= 1
        assert task_service.get_task_delegated_credential(
            expired_task_id, user_id, tenant_id,
        ) is None

        child_code = """
import sys
from backend.services import task_service

task_id, user_id, tenant_id = sys.argv[1:4]
row = task_service.get_task_delegated_credential(task_id, user_id, tenant_id)
if row is None:
    raise SystemExit(2)
print("__TASK_CREDENTIAL__" + row[0])
for other_user, other_tenant in (("another-user", tenant_id), (user_id, "another-tenant")):
    if task_service.get_task_delegated_credential(task_id, other_user, other_tenant) is not None:
        raise SystemExit(3)
"""
        child_env = os.environ.copy()
        child_env["PYTHONIOENCODING"] = "utf-8"
        result = subprocess.run(
            [sys.executable, "-c", child_code, task_id, user_id, tenant_id],
            cwd=Path(__file__).resolve().parents[3],
            env=child_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            check=False,
        )
        assert result.returncode == 0, "不同 Worker 未能安全读取任务凭证"
        assert result.stdout.splitlines().count(
            "__TASK_CREDENTIAL__enc:encrypted-probe",
        ) == 1

        task_service.update_status(task_id, TaskStatus.PAUSED)
        task_service.refresh_task_delegated_credential(
            task_id,
            user_id,
            tenant_id,
            "enc:refreshed-probe",
            datetime.now(timezone.utc) + timedelta(minutes=5),
        )
        refreshed = task_service.get_task_delegated_credential(
            task_id, user_id, tenant_id,
        )
        assert refreshed is not None
        assert refreshed[0] == "enc:refreshed-probe"

        # PAUSED 任务需先恢复到 RUNNING，再进入正常的失败终态。
        task_service.update_status(task_id, TaskStatus.RUNNING)
        task_service.update_status(task_id, TaskStatus.FAILED)
        assert task_service.get_task_delegated_credential(
            task_id, user_id, tenant_id,
        ) is None
        with pytest.raises(LookupError):
            task_service.store_task_delegated_credential(
                task_id,
                user_id,
                tenant_id,
                "enc:after-terminal-probe",
                datetime.now(timezone.utc) + timedelta(minutes=5),
            )

        for terminal_task_id, terminal_status in (
            (success_task_id, TaskStatus.SUCCESS),
            (cancelled_task_id, TaskStatus.CANCELLED),
        ):
            task_service.create_task(
                user_id,
                f"{terminal_status.value} delegation cleanup probe",
                tenant_id=tenant_id,
                biz_type="agent_chat_long",
                extra_input={"product_id": "agent"},
                task_id=terminal_task_id,
            )
            task_service.store_task_delegated_credential(
                terminal_task_id,
                user_id,
                tenant_id,
                f"enc:{terminal_status.value.lower()}-probe",
                datetime.now(timezone.utc) + timedelta(minutes=5),
            )
            task_service.update_status(terminal_task_id, TaskStatus.RUNNING)
            task_service.update_status(terminal_task_id, terminal_status)
            assert task_service.get_task_delegated_credential(
                terminal_task_id, user_id, tenant_id,
            ) is None

        with task_service._pooled_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM task_delegated_credentials "
                "WHERE task_id = ANY(%s)",
                ([uuid.UUID(item) for item in task_ids],),
            )
            assert cur.fetchone()[0] == 0
    finally:
        if task_ids:
            with task_service._pooled_conn() as conn, conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM tasks WHERE id = ANY(%s)",
                    ([uuid.UUID(item) for item in task_ids],),
                )
