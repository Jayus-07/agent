"""真实 Celery Worker 中验证 MCP OBO 会话撤销即时生效。"""
from __future__ import annotations

import os
import subprocess
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import urlparse

import pytest

pytestmark = pytest.mark.skipif(
    os.getenv("MCP_WORKER_DELEGATION_TEST") != "1"
    or os.getenv("MCP_PERSISTENCE_TEST") != "1",
    reason="只在 CI 或显式隔离 PostgreSQL/Redis 环境运行真实 Worker 验收",
)


def _require_loopback_redis_urls() -> dict[str, str]:
    names = {
        "auth": "AUTH_REDIS_URL",
        "broker": "CELERY_BROKER_URL",
        "result": "CELERY_RESULT_BACKEND",
        "control": "MCP_WORKER_CONTROL_REDIS_URL",
    }
    urls = {name: os.getenv(env_name, "") for name, env_name in names.items()}
    parsed_urls = {name: urlparse(value) for name, value in urls.items()}
    for name, parsed in parsed_urls.items():
        if (
            parsed.scheme != "redis"
            or parsed.hostname != "127.0.0.1"
            or parsed.username is not None
            or parsed.password is not None
        ):
            pytest.fail(
                f"{name} Redis 必须是无凭据的 127.0.0.1 服务",
            )
    try:
        ports = {parsed.port for parsed in parsed_urls.values()}
    except ValueError as exc:
        pytest.fail(f"Worker Redis URL 端口无效：{exc}")
    if len(ports) != 1:
        pytest.fail("Worker 验收必须使用同一套隔离 Redis 服务")
    port = ports.pop()
    if port not in {6380, 6382}:
        pytest.fail("Worker 验收只允许 CI 6380 或本机隔离 6382 Redis")
    if port == 6380:
        if os.getenv("CI", "").lower() != "true":
            pytest.fail("本机验收不得连接共享开发 Redis 6380")
        expected_databases = {
            "auth": "14",
            "broker": "12",
            "result": "13",
            "control": "15",
        }
    else:
        if os.getenv("CI", "").lower() == "true":
            pytest.fail("CI Worker 验收必须使用 CI 专用 Redis 服务 6380")
        expected_databases = {
            "auth": "0",
            "broker": "1",
            "result": "2",
            "control": "3",
        }
    for name, parsed in parsed_urls.items():
        database = parsed.path.strip("/")
        if not database.isdigit() or database != expected_databases[name]:
            pytest.fail(f"{name} Redis 必须使用隔离 DB {expected_databases[name]}")
    return urls


def _require_local_test_database() -> None:
    from backend.config.database import MEMORY_DB_CONFIG

    config = MEMORY_DB_CONFIG
    if config["host"] not in {"localhost", "127.0.0.1", "::1"}:
        pytest.fail("拒绝连接非本机 Worker 委托验收数据库")
    if not str(config["dbname"]).endswith("_test"):
        pytest.fail("拒绝向非测试 Worker 委托验收数据库写入")


def test_real_celery_worker_rechecks_session_before_mcp_obo(
    monkeypatch, tmp_path,
):
    _require_local_test_database()
    urls = _require_loopback_redis_urls()

    from celery import Celery
    from cryptography.fernet import Fernet
    from redis import Redis

    from backend.config import redis as redis_config
    from backend.infra.redis import client as redis_client_module
    from backend.infra.redis.client import get_auth_redis
    from backend.security import local_jwt, task_delegation
    from backend.services import task_service
    from backend.shared.crypto import invalidate_fernet_cache

    user_id = "42"
    tenant_id = f"mcp-worker-revocation-{uuid.uuid4().hex}"
    probe_id = uuid.uuid4().hex
    task_id = str(uuid.uuid4())
    ready_key = f"mcp-worker-probe:{probe_id}:ready"
    continue_key = f"mcp-worker-probe:{probe_id}:continue"
    queue = f"mcp-worker-probe-{probe_id}"

    monkeypatch.setenv("JWT_SECRET", Fernet.generate_key().decode("ascii"))
    monkeypatch.setenv(
        "SECRETS_ENCRYPTION_KEY", Fernet.generate_key().decode("ascii"),
    )
    monkeypatch.setenv("AUTH_REDIS_ENABLED", "true")
    monkeypatch.setenv("AUTH_REDIS_URL", urls["auth"])
    monkeypatch.setenv("REDIS_ENABLED", "false")
    monkeypatch.setenv("CELERY_BROKER_URL", urls["broker"])
    monkeypatch.setenv("CELERY_RESULT_BACKEND", urls["result"])
    monkeypatch.setenv("MCP_WORKER_CONTROL_REDIS_URL", urls["control"])
    monkeypatch.setattr(redis_config, "AUTH_REDIS_ENABLED", True)
    monkeypatch.setattr(redis_config, "AUTH_REDIS_URL", urls["auth"])
    monkeypatch.setattr(redis_client_module, "_auth_client", None)
    monkeypatch.setattr(redis_client_module, "_last_auth_probe_fail", 0.0)
    invalidate_fernet_cache()

    auth_redis = get_auth_redis()
    if auth_redis is None:
        pytest.fail("隔离 Auth Redis 不可用，无法运行会话撤销验收")
    control_redis = Redis.from_url(urls["control"], decode_responses=True)
    auth_key = ""
    worker = None
    task_created = False
    result = None
    log_handle = None
    worker_log = tmp_path / "celery-worker.log"

    try:
        task_service.ensure_schema()
        token_payload = local_jwt.issue_access_token(
            user_id=42,
            username="mcp-worker-revocation-test",
            tenant_id=tenant_id,
            ttl_seconds=900,
        )
        token = token_payload["token"]
        claims = local_jwt.verify_access_token(token)
        assert claims is not None
        auth_key = local_jwt.session_key(claims) or ""
        assert auth_key
        auth_redis.set(auth_key, "active", ex=900)

        task_service.create_task(
            user_id,
            "MCP worker session revocation probe",
            tenant_id=tenant_id,
            biz_type="agent_chat_long",
            extra_input={"product_id": "agent"},
            task_id=task_id,
        )
        task_created = True
        assert task_delegation.store_task_subject_token(
            task_id,
            user_id=user_id,
            tenant_id=tenant_id,
            token=token,
        )

        client = Celery(
            "mcp-worker-revocation-test",
            broker=urls["broker"],
            backend=urls["result"],
        )
        client.conf.update(
            task_serializer="json",
            result_serializer="json",
            accept_content=["json"],
        )
        command = [
            sys.executable,
            "-m",
            "celery",
            "-A",
            "backend.tasks.celery_app:celery_app",
            "worker",
            "--pool=solo",
            "--concurrency=1",
            "--loglevel=WARNING",
            f"--queues={queue}",
            "--without-gossip",
            "--without-mingle",
            "--without-heartbeat",
            "--include=backend.tests.mcp_worker_revocation_task",
        ]
        log_handle = worker_log.open("w", encoding="utf-8")
        worker = subprocess.Popen(
            command,
            cwd=Path(__file__).resolve().parents[2],
            env=os.environ.copy(),
            stdin=subprocess.DEVNULL,
            stdout=log_handle,
            stderr=subprocess.STDOUT,
        )
        result = client.send_task(
            "tests.mcp.worker_session_revocation_probe",
            args=[task_id, user_id, tenant_id, ready_key, continue_key],
            queue=queue,
        )

        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if control_redis.exists(ready_key):
                break
            if result.ready():
                pytest.fail(
                    "Celery Worker 探针未就绪即返回："
                    f"{result.get(timeout=1, propagate=False)}"
                )
            if worker.poll() is not None:
                log_handle.flush()
                pytest.fail(
                    "Celery Worker 在探针就绪前退出："
                    f"{worker_log.read_text(encoding='utf-8', errors='replace')}"
                )
            time.sleep(0.1)
        else:
            pytest.fail("Celery Worker 未能在 60 秒内读取任务委托凭证")

        assert auth_redis.delete(auth_key) == 1
        control_redis.rpush(continue_key, "session-revoked")
        outcome = result.get(timeout=30, propagate=False)

        assert outcome == {
            "stage": "obo_rejected",
            "active_before_revoke": True,
            "error_code": "oauth_delegation_context_inactive",
        }
    finally:
        if worker is not None and worker.poll() is None:
            worker.terminate()
            try:
                worker.wait(timeout=10)
            except subprocess.TimeoutExpired:
                worker.kill()
                worker.wait(timeout=5)
        if log_handle is not None:
            log_handle.close()
        if result is not None:
            result.forget()
        if auth_key:
            auth_redis.delete(auth_key)
        control_redis.delete(ready_key, continue_key)
        if task_created:
            with task_service._pooled_conn() as conn, conn.cursor() as cursor:
                cursor.execute(
                    "DELETE FROM task_delegated_credentials WHERE task_id = %s",
                    (task_id,),
                )
                cursor.execute("DELETE FROM tasks WHERE id = %s", (task_id,))
        control_redis.close()
        invalidate_fernet_cache()
