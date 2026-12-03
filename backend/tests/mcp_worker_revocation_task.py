"""仅供隔离集成测试使用的 MCP 会话撤销 Celery 任务。"""
from __future__ import annotations

import os
from unittest.mock import patch

from backend.tasks.celery_app import celery_app


@celery_app.task(name="tests.mcp.worker_session_revocation_probe")
def worker_session_revocation_probe(
    task_id: str,
    user_id: str,
    tenant_id: str,
    ready_key: str,
    continue_key: str,
) -> dict[str, str | bool]:
    """加载真实任务密文，等待会话撤销后走一次真实 OBO 头解析入口。"""
    import redis

    from backend.infra.mcp_registry.oauth import McpOAuthExchangeError
    from backend.infra.mcp_registry.store import (
        McpConnectionRuntime,
        McpRegistrySnapshot,
        McpToolRuntime,
        inject_snapshot_for_tests,
        resolve_headers,
    )
    from backend.orchestration.checkpoint.task_executor import TaskGraphExecutor
    from backend.security.delegated_token_context import (
        active_local_access_token_claims,
        get_current_subject_token,
    )
    from backend.services import task_service

    record = task_service.get_task(task_id)
    if record is None:
        return {"stage": "task_record_missing"}

    control = redis.Redis.from_url(
        os.environ["MCP_WORKER_CONTROL_REDIS_URL"], decode_responses=True,
    )
    try:
        executor = TaskGraphExecutor(graph=object(), poll_control_flags=False)

        def run_graph(_record, **_kwargs) -> dict[str, str | bool]:
            token = get_current_subject_token(
                user_id=user_id, tenant_id=tenant_id,
            )
            active_before = active_local_access_token_claims(
                token, user_id=user_id, tenant_id=tenant_id,
            ) is not None
            if not token or not active_before:
                return {"stage": "session_inactive_before_revoke"}

            control.set(ready_key, "1", ex=60)
            if control.blpop(continue_key, timeout=45) is None:
                return {"stage": "revoke_wait_timed_out"}

            capability = "mcp.worker_session_revocation_probe"
            connection_id = "worker-session-revocation-probe"
            inject_snapshot_for_tests(McpRegistrySnapshot(
                loaded=True,
                tools={
                    capability: McpToolRuntime(
                        capability=capability,
                        tool_id=1,
                        connection_id=connection_id,
                        upstream_tool_name="probe",
                        tenant_id=tenant_id,
                        spec=None,
                    ),
                },
                connections={
                    connection_id: McpConnectionRuntime(
                        connection_id=connection_id,
                        base_url="https://mcp.invalid/mcp",
                        auth_type="oauth_on_behalf_of",
                        network_scope="public",
                        # 会话复核必须先于解密或任何 Token Exchange。
                        secret_cipher="",
                        auth_config={},
                    ),
                },
            ))
            try:
                resolve_headers(
                    capability, user_id=user_id, tenant_id=tenant_id,
                )
            except McpOAuthExchangeError as exc:
                return {
                    "stage": "obo_rejected",
                    "active_before_revoke": active_before,
                    "error_code": str(exc),
                }
            return {
                "stage": "obo_allowed_after_revoke",
                "active_before_revoke": active_before,
            }

        executor._execute_inner = run_graph
        with (
            patch(
                "backend.prompts.hot_reload.ensure_prompt_snapshot_fresh",
                return_value=None,
            ),
            patch(
                "backend.prompts.service.prompt_service.pin_snapshot",
                return_value=None,
            ),
        ):
            return executor.execute(record)
    finally:
        control.close()
