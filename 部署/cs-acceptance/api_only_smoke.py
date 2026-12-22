"""仅对经预检的隔离 API-only 环境运行客服合成业务链。"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

import api_only_preflight as preflight

REPO_ROOT = Path(__file__).resolve().parents[2]
CONVERSATION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,128}$")
AGENT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
USER_ID_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
ATTEMPT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{7,39}$")
SYNTHETIC_MESSAGE = "客服 API-only 合成验收：坐席回复持久化确认。"
HANDOFF_KEY_PREFIX = "cs-api-handoff-"
API_SERVICES = sorted(
    preflight.API_SERVICES | preflight.WORKER_SERVICES | preflight.DATA_SERVICES
)


class SmokeError(RuntimeError):
    """已脱敏的验收失败信息。"""


class NoRedirectHandler(HTTPRedirectHandler):
    """禁止 API 响应把带登录态的请求转发到其它地址。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def validate_conversation_id(value: str) -> bool:
    return bool(CONVERSATION_ID_RE.fullmatch(value or ""))


def missing_synthetic_credentials(
    run_id: str,
    credentials: dict[str, tuple[str, str]],
) -> list[str]:
    """在发出任何请求前核对三种身份均为本批专用账号。"""
    missing_roles = []
    for role in ("customer", "supervisor", "agent"):
        username, password = credentials.get(role, ("", ""))
        if username != f"{run_id}-{role}" or not password:
            missing_roles.append(role)
    return missing_roles


def handoff_idempotency_key(run_id: str, conversation_id: str) -> str:
    """为这次合成会话产生稳定键，不把会话标识写入日志或请求头。"""
    digest = hashlib.sha256(
        f"{run_id}\0{conversation_id}".encode("utf-8")
    ).hexdigest()[:48]
    return f"{HANDOFF_KEY_PREFIX}{digest}"


def validate_attestation(attestation: Any, profile: dict[str, Any]) -> list[str]:
    """核对运行前由只读 Docker 盘点生成的版本/隔离声明。"""
    root = attestation if isinstance(attestation, dict) else {}
    expected_keys = {
        "runId",
        "projectName",
        "sourceSha",
        "backendImage",
        "gatewayConfigSha256",
        "tenantId",
        "production",
        "loopbackOnly",
        "publicFrontends",
        "isolatedNetwork",
        "services",
        "namespaces",
        "host",
        "modelProvidersConfigured",
        "schemaMatchesRelease",
    }
    errors = ["attestation.keys"] if set(root) != expected_keys else []
    release = profile.get("release")
    release = release if isinstance(release, dict) else {}
    tenant = profile.get("tenant")
    tenant = tenant if isinstance(tenant, dict) else {}
    namespaces = profile.get("namespaces")
    namespaces = namespaces if isinstance(namespaces, dict) else {}
    host = profile.get("host")
    host = host if isinstance(host, dict) else {}
    expected_namespaces = {
        "database": namespaces.get("database"),
        "cacheRedis": namespaces.get("cacheRedis"),
        "authRedis": namespaces.get("authRedis"),
        "queue": namespaces.get("queue"),
    }
    expected_host = {
        key: host.get(key)
        for key in ("cpuCores", "memoryMiB", "availableMemoryMiB", "availableDiskMiB")
    }
    comparisons = {
        "runId": profile.get("runId"),
        "projectName": profile.get("projectName"),
        "sourceSha": release.get("sourceSha"),
        "backendImage": release.get("backendImage"),
        "gatewayConfigSha256": release.get("gatewayConfigFileSha256"),
        "tenantId": tenant.get("tenantId"),
        "namespaces": expected_namespaces,
        "host": expected_host,
    }
    for name, expected in comparisons.items():
        if root.get(name) != expected:
            errors.append(f"attestation.{name}")
    if root.get("production") is not False:
        errors.append("attestation.production")
    if root.get("loopbackOnly") is not True:
        errors.append("attestation.loopbackOnly")
    if root.get("publicFrontends") != []:
        errors.append("attestation.publicFrontends")
    if root.get("isolatedNetwork") is not True:
        errors.append("attestation.isolatedNetwork")
    services = root.get("services")
    if (
        not isinstance(services, list)
        or len(services) != len(API_SERVICES)
        or any(type(item) is not str for item in services)
        or set(services) != set(API_SERVICES)
    ):
        errors.append("attestation.services")
    if root.get("modelProvidersConfigured") is not False:
        errors.append("attestation.modelProvidersConfigured")
    if root.get("schemaMatchesRelease") is not True:
        errors.append("attestation.schemaMatchesRelease")
    return sorted(set(errors))


def validate_conversation_manifest(
    manifest: Any,
    profile: dict[str, Any],
) -> list[str]:
    """核对由隔离容器内 ConversationManager 创建的会话证明。"""
    root = manifest if isinstance(manifest, dict) else {}
    expected_keys = {
        "schemaVersion",
        "kind",
        "runId",
        "projectName",
        "sourceSha",
        "backendImage",
        "gatewayConfigSha256",
        "tenantId",
        "conversationId",
        "attemptId",
        "customerUserIdSha256",
        "conversationStatus",
        "handlingMode",
        "createdBy",
        "createdAt",
    }
    errors = ["conversationManifest.keys"] if set(root) != expected_keys else []
    release = profile.get("release", {})
    tenant = profile.get("tenant", {})
    comparisons = {
        "runId": profile.get("runId"),
        "projectName": profile.get("projectName"),
        "sourceSha": release.get("sourceSha"),
        "backendImage": release.get("backendImage"),
        "gatewayConfigSha256": release.get("gatewayConfigFileSha256"),
        "tenantId": tenant.get("tenantId"),
    }
    for name, expected in comparisons.items():
        if root.get(name) != expected:
            errors.append(f"conversationManifest.{name}")
    if root.get("schemaVersion") != 1:
        errors.append("conversationManifest.schemaVersion")
    if root.get("kind") != "cs-api-only-synthetic-conversation":
        errors.append("conversationManifest.kind")
    conversation_id = root.get("conversationId")
    if (
        not isinstance(conversation_id, str)
        or not validate_conversation_id(conversation_id)
        or len(conversation_id) > 64
    ):
        errors.append("conversationManifest.conversationId")
    attempt_id = root.get("attemptId")
    if not isinstance(attempt_id, str) or ATTEMPT_ID_RE.fullmatch(attempt_id) is None:
        errors.append("conversationManifest.attemptId")
    user_hash = root.get("customerUserIdSha256")
    if not isinstance(user_hash, str) or USER_ID_SHA256_RE.fullmatch(user_hash) is None:
        errors.append("conversationManifest.customerUserIdSha256")
    if root.get("conversationStatus") != "open":
        errors.append("conversationManifest.conversationStatus")
    if root.get("handlingMode") != "ai":
        errors.append("conversationManifest.handlingMode")
    if root.get("createdBy") != "ConversationManager.create":
        errors.append("conversationManifest.createdBy")
    if not isinstance(root.get("createdAt"), str) or not root["createdAt"]:
        errors.append("conversationManifest.createdAt")
    return sorted(set(errors))


def _request_json(
    base_url: str,
    client_app: str,
    token: str | None,
    path: str,
    body: dict[str, Any] | None = None,
    *,
    idempotency_key: str | None = None,
) -> tuple[dict[str, Any], str | None]:
    headers = {"Accept": "application/json", "X-Client-App": client_app}
    if idempotency_key is not None:
        if (
            not idempotency_key
            or len(idempotency_key) > 128
            or any(char in idempotency_key for char in "\r\n")
        ):
            raise SmokeError("idempotency-key-invalid")
        headers["Idempotency-Key"] = idempotency_key
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = Request(
        f"{base_url.rstrip('/')}/{path.lstrip('/')}",
        data=data,
        headers=headers,
    )
    opener = build_opener(ProxyHandler({}), NoRedirectHandler())
    try:
        with opener.open(request, timeout=15) as response:
            raw = response.read(2_000_001)
            if len(raw) > 2_000_000:
                raise SmokeError("response-too-large")
            payload = json.loads(raw.decode("utf-8"))
            if not isinstance(payload, dict):
                raise SmokeError("invalid-json-response")
            trace_id = response.headers.get("X-Trace-Id")
            return payload, trace_id
    except HTTPError as exc:
        raise SmokeError(f"http-{exc.code}") from None
    except (URLError, TimeoutError, UnicodeError, json.JSONDecodeError):
        raise SmokeError("request-failed") from None


def _data(payload: dict[str, Any]) -> dict[str, Any]:
    if "code" in payload:
        if payload.get("code") != 200:
            raise SmokeError("application-rejected-request")
        value = payload.get("data")
        if not isinstance(value, dict):
            raise SmokeError("invalid-result-envelope")
        return value
    return payload


def verify_trace_linkage(
    detail: dict[str, Any],
    trace_response: dict[str, Any],
    conversation_id: str,
    message_id: str,
) -> tuple[list[str], list[str]]:
    """核对会话消息行中的 trace_id 与 TraceStore 可读记录完全一致。"""
    messages = detail.get("messages")
    traces = trace_response.get("traces")
    message_trace_ids = sorted(
        {
            item["trace_id"]
            for item in messages or []
            if isinstance(item, dict)
            and isinstance(item.get("trace_id"), str)
            and item["trace_id"]
        }
    )
    stored_trace_ids = sorted(
        {
            item["id"]
            for item in traces or []
            if isinstance(item, dict)
            and isinstance(item.get("id"), str)
            and item["id"]
        }
    )
    if (
        detail.get("conversation_id") != conversation_id
        or trace_response.get("conversation_id") != conversation_id
        or not isinstance(messages, list)
        or not isinstance(traces, list)
        or not any(
            isinstance(item, dict)
            and item.get("message_id") == message_id
            and item.get("sender_type") == "human_agent"
            and item.get("content") == SYNTHETIC_MESSAGE
            for item in messages
        )
        or message_trace_ids != stored_trace_ids
    ):
        raise SmokeError("conversation-trace-database-linkage-mismatch")
    return message_trace_ids, stored_trace_ids


def _login(
    base_url: str,
    run_id: str,
    role: str,
    username: str,
    password: str,
) -> tuple[str, dict[str, Any], str | None]:
    expected_username = f"{run_id}-{role}"
    if username != expected_username or not password:
        raise SmokeError(f"{role}-synthetic-credentials-required")
    client_app = "web" if role == "customer" else "cs"
    payload, trace_id = _request_json(
        base_url,
        client_app,
        None,
        "auth/login",
        {"username": username, "password": password, "clientId": client_app},
    )
    data = _data(payload)
    user_info = data.get("userInfo")
    token = data.get("token")
    if not isinstance(user_info, dict) or not isinstance(token, str) or not token:
        raise SmokeError(f"{role}-login-response-invalid")
    if user_info.get("username") != expected_username:
        raise SmokeError(f"{role}-identity-mismatch")
    if user_info.get("tenantId") is None:
        raise SmokeError(f"{role}-tenant-missing")
    expected_cs_role = {
        "customer": None,
        "supervisor": "supervisor",
        "agent": "agent",
    }[role]
    if user_info.get("csRole") != expected_cs_role:
        raise SmokeError(f"{role}-role-mismatch")
    return token, user_info, trace_id


def run_flow(
    profile: dict[str, Any],
    attestation: dict[str, Any],
    conversation_manifest: dict[str, Any],
    credentials: dict[str, tuple[str, str]],
    *,
    offer_wait_seconds: int = 15,
) -> dict[str, Any]:
    """经真实登录与 API 完成一次合成转人工、定向派单、接单和消息回读。"""
    errors = preflight.validate_profile(profile, REPO_ROOT)
    if errors:
        raise SmokeError("profile-blocked:" + ",".join(errors))
    errors = validate_attestation(attestation, profile)
    if errors:
        raise SmokeError("attestation-blocked:" + ",".join(errors))
    errors = validate_conversation_manifest(conversation_manifest, profile)
    if errors:
        raise SmokeError("conversation-manifest-blocked:" + ",".join(errors))
    conversation_id = conversation_manifest["conversationId"]
    if not validate_conversation_id(conversation_id):
        raise SmokeError("synthetic-conversation-id-invalid")
    run_id = profile["runId"]
    missing_roles = missing_synthetic_credentials(run_id, credentials)
    if missing_roles:
        raise SmokeError("missing-synthetic-credentials:" + ",".join(missing_roles))
    base_url = profile["endpoint"]["baseUrl"].rstrip("/")
    expected_tenant = profile["tenant"]["tenantId"]
    tokens: dict[str, str] = {}
    traces: dict[str, str] = {}
    for role in ("customer", "supervisor", "agent"):
        username, password = credentials.get(role, ("", ""))
        tokens[role], user_info, trace_id = _login(
            base_url, run_id, role, username, password
        )
        if user_info.get("tenantId") != expected_tenant:
            raise SmokeError(f"{role}-tenant-mismatch")
        if role == "customer":
            user_id = user_info.get("userId")
            if type(user_id) not in (str, int) or not str(user_id).strip():
                raise SmokeError("customer-user-id-missing")
            user_hash = hashlib.sha256(str(user_id).encode("utf-8")).hexdigest()
            if user_hash != conversation_manifest["customerUserIdSha256"]:
                raise SmokeError("customer-conversation-owner-mismatch")
        if trace_id:
            traces[f"login_{role}"] = trace_id

    encoded_conversation = quote(conversation_id, safe="")
    customer_history, trace_id = _request_json(
        base_url,
        "web",
        tokens["customer"],
        f"cs/conversations/my/{encoded_conversation}/messages",
    )
    customer_history = _data(customer_history)
    if customer_history.get("conversation_id") != conversation_id:
        raise SmokeError("conversation-owner-check-failed")
    if (
        customer_history.get("handoff_state") != "none"
        or customer_history.get("messages") != []
    ):
        raise SmokeError("conversation-manifest-is-not-a-fresh-empty-session")
    if customer_history.get("handoff_state") not in ("none", "ai_active"):
        raise SmokeError("conversation-not-fresh")
    if trace_id:
        traces["customer_history_before"] = trace_id

    agent_status, trace_id = _request_json(
        base_url, "cs", tokens["agent"], "cs/agents/me/status"
    )
    agent_status = _data(agent_status)
    agent_id = agent_status.get("agent_id")
    if (
        not isinstance(agent_id, str)
        or AGENT_ID_RE.fullmatch(agent_id) is None
        or agent_status.get("status") not in ("online", "busy")
        or agent_status.get("accepting") is not True
    ):
        raise SmokeError("synthetic-agent-not-eligible")
    if trace_id:
        traces["agent_status"] = trace_id

    agent_list, trace_id = _request_json(
        base_url, "cs", tokens["supervisor"], "cs/agents"
    )
    agent_list = _data(agent_list)
    agent_matches = [
        row
        for row in agent_list.get("agents", [])
        if isinstance(row, dict) and row.get("agent_id") == agent_id
    ]
    if len(agent_matches) != 1 or agent_matches[0].get("transferable") is not True:
        raise SmokeError("supervisor-cannot-confirm-agent-eligibility")
    if trace_id:
        traces["supervisor_agent_list"] = trace_id

    key = handoff_idempotency_key(run_id, conversation_id)
    handoff, trace_id = _request_json(
        base_url,
        "web",
        tokens["customer"],
        f"cs/conversations/{encoded_conversation}/handoff",
        {},
        idempotency_key=key,
    )
    if trace_id:
        traces["handoff"] = trace_id
    handoff = _data(handoff)
    handoff_id = handoff.get("handoff_id")
    if (
        handoff.get("conversation_id") != conversation_id
        or not isinstance(handoff_id, str)
        or handoff.get("handoff_state") != "waiting_human"
        or handoff.get("reused") is not False
    ):
        raise SmokeError("handoff-response-invalid")

    encoded_handoff = quote(handoff_id, safe="")
    invalid_target_id = f"{run_id}-missing-agent"
    if invalid_target_id == agent_id:
        raise SmokeError("synthetic-invalid-target-collides-with-agent")
    try:
        _request_json(
            base_url,
            "cs",
            tokens["supervisor"],
            f"cs/handoffs/{encoded_handoff}/reassign",
            {
                "target_agent_id": invalid_target_id,
                "reason": f"{run_id} invalid-target rejection check",
            },
        )
    except SmokeError as exc:
        if str(exc) != "http-409":
            raise SmokeError("invalid-target-rejection-unexpected") from None
    else:
        raise SmokeError("invalid-target-was-accepted")

    reassigned, trace_id = _request_json(
        base_url,
        "cs",
        tokens["supervisor"],
        f"cs/handoffs/{encoded_handoff}/reassign",
        {
            "target_agent_id": agent_id,
            "reason": f"{run_id} API-only synthetic acceptance",
        },
    )
    reassigned = _data(reassigned)
    if (
        reassigned.get("handoff_id") != handoff_id
        or reassigned.get("conversation_id") != conversation_id
        or reassigned.get("agent_id") != agent_id
        or reassigned.get("handoff_state") != "agent_offered"
    ):
        raise SmokeError("supervisor-reassign-failed")
    if trace_id:
        traces["supervisor_reassign"] = trace_id

    deadline = time.monotonic() + offer_wait_seconds
    offer = None
    while time.monotonic() <= deadline:
        offer_list, trace_id = _request_json(
            base_url, "cs", tokens["agent"], "cs/agents/me/offers"
        )
        offer_list = _data(offer_list)
        offer = next(
            (
                item
                for item in offer_list.get("items", [])
                if isinstance(item, dict) and item.get("handoff_id") == handoff_id
            ),
            None,
        )
        if (
            offer is not None
            and offer.get("conversation_id") == conversation_id
            and offer.get("handoff_state") == "agent_offered"
        ):
            break
        offer = None
        time.sleep(min(1, max(0, deadline - time.monotonic())))
    if offer is None or type(offer.get("assignment_version")) is not int:
        raise SmokeError("agent-offer-not-visible")
    if trace_id:
        traces["agent_offer"] = trace_id

    accepted, trace_id = _request_json(
        base_url,
        "cs",
        tokens["agent"],
        f"cs/agents/me/offers/{encoded_handoff}/accept",
        {"offer_version": offer["assignment_version"]},
    )
    accepted = _data(accepted)
    if (
        accepted.get("handoff_id") != handoff_id
        or accepted.get("conversation_id") != conversation_id
        or accepted.get("agent_id") != agent_id
        or accepted.get("handoff_state") != "human_active"
    ):
        raise SmokeError("agent-accept-failed")
    if trace_id:
        traces["agent_accept"] = trace_id

    message, trace_id = _request_json(
        base_url,
        "cs",
        tokens["agent"],
        f"cs/conversations/{encoded_conversation}/agent-messages",
        {"content": SYNTHETIC_MESSAGE},
    )
    message = _data(message)
    message_id = message.get("message_id")
    if (
        not isinstance(message_id, str)
        or not message_id
        or message.get("sender_type") != "human_agent"
        or message.get("content") != SYNTHETIC_MESSAGE
    ):
        raise SmokeError("agent-message-response-invalid")
    if trace_id:
        traces["agent_message"] = trace_id

    for read_number in (1, 2):
        history, trace_id = _request_json(
            base_url,
            "web",
            tokens["customer"],
            f"cs/conversations/my/{encoded_conversation}/messages",
        )
        history = _data(history)
        if history.get("conversation_id") != conversation_id:
            raise SmokeError("customer-history-conversation-mismatch")
        handoff_meta = history.get("handoff_meta")
        if (
            history.get("handoff_state") != "human_active"
            or not isinstance(handoff_meta, dict)
            or handoff_meta.get("handoff_id") != handoff_id
            or handoff_meta.get("handoff_state") != "human_active"
        ):
            raise SmokeError("customer-handoff-state-mismatch")
        messages = history.get("messages")
        if not isinstance(messages, list) or not any(
            isinstance(item, dict)
            and item.get("message_id") == message_id
            and item.get("content") == SYNTHETIC_MESSAGE
            for item in messages
        ):
            raise SmokeError("agent-message-not-persisted")
        if trace_id:
            traces[f"customer_history_{read_number}"] = trace_id

    # 主管详情和会话 Trace 路由均从 PostgreSQL 读取；用同一消息 ID 对账，
    # 再逐项核对 CSMessage.trace_id 与 TraceStore 返回的真实 Trace ID。
    detail, trace_id = _request_json(
        base_url,
        "cs",
        tokens["supervisor"],
        f"cs/conversations/{encoded_conversation}",
    )
    detail = _data(detail)
    if detail.get("conversation_id") != conversation_id:
        raise SmokeError("supervisor-database-message-readback-failed")
    detail_messages = detail.get("messages")
    if not isinstance(detail_messages, list) or sum(
        1
        for item in detail_messages
        if isinstance(item, dict)
        and item.get("message_id") == message_id
        and item.get("sender_type") == "human_agent"
        and item.get("content") == SYNTHETIC_MESSAGE
    ) != 1:
        raise SmokeError("supervisor-database-message-readback-failed")
    if trace_id:
        traces["supervisor_conversation_detail"] = trace_id

    conversation_traces, trace_id = _request_json(
        base_url,
        "cs",
        tokens["supervisor"],
        f"cs/conversations/{encoded_conversation}/traces",
    )
    conversation_traces = _data(conversation_traces)
    message_trace_ids, stored_trace_ids = verify_trace_linkage(
        detail, conversation_traces, conversation_id, message_id
    )
    if trace_id:
        traces["supervisor_conversation_traces"] = trace_id

    closed, trace_id = _request_json(
        base_url,
        "cs",
        tokens["agent"],
        f"cs/conversations/{encoded_conversation}/close",
        {},
    )
    closed = _data(closed)
    if (
        closed.get("conversation_id") != conversation_id
        or closed.get("handoff_state") != "closed"
    ):
        raise SmokeError("synthetic-handoff-close-failed")
    if trace_id:
        traces["agent_cleanup_close"] = trace_id

    closed_history, trace_id = _request_json(
        base_url,
        "web",
        tokens["customer"],
        f"cs/conversations/my/{encoded_conversation}/messages",
    )
    closed_history = _data(closed_history)
    if (
        closed_history.get("conversation_id") != conversation_id
        or closed_history.get("handoff_state") != "closed"
    ):
        raise SmokeError("customer-close-readback-failed")
    if trace_id:
        traces["customer_close_readback"] = trace_id

    return {
        "status": "PASS",
        "runId": run_id,
        "conversationId": conversation_id,
        "handoffId": handoff_id,
        "agentId": agent_id,
        "messageId": message_id,
        "persistedAfterSecondRead": True,
        "supervisorDatabaseReadback": True,
        "conversationTraceLinkageVerified": True,
        "syntheticHandoffClosed": True,
        "messageTraceIds": message_trace_ids,
        "storedConversationTraceIds": stored_trace_ids,
        "invalidTargetRejected": True,
        "traceCorrelation": (
            "request trace ids are per-call; business ids link the flow"
        ),
        "traceIds": traces,
    }


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise SmokeError("json-file-unreadable") from None
    if not isinstance(value, dict):
        raise SmokeError("json-file-invalid")
    return value


def main() -> int:
    parser = argparse.ArgumentParser(description="客服 API-only 合成业务写链路验收")
    parser.add_argument("--profile", required=True, type=Path)
    parser.add_argument("--attestation", type=Path)
    parser.add_argument("--conversation-manifest", type=Path)
    parser.add_argument("--offer-wait-seconds", type=int, default=15)
    parser.add_argument("--execute", action="store_true", help="显式允许发送合成业务 API")
    args = parser.parse_args()
    profile = _read_json(args.profile)
    errors = preflight.validate_profile(profile, REPO_ROOT)
    if errors:
        print("BLOCKED: profile invalid; " + ",".join(errors))
        return 2
    if not args.execute:
        print("DRY-RUN: 未发出网络请求；需明确指定 --execute 才会运行合成 API 流程。")
        return 0
    if args.attestation is None or args.conversation_manifest is None:
        print("BLOCKED: --execute 需要只读运行 attestation 与会话 manifest")
        return 2
    if not 1 <= args.offer_wait_seconds <= 30:
        print("BLOCKED: offer 等待时间只允许 1-30 秒")
        return 2
    attestation = _read_json(args.attestation)
    errors = validate_attestation(attestation, profile)
    if errors:
        print("BLOCKED: runtime attestation mismatch; " + ",".join(errors))
        return 2
    conversation_manifest = _read_json(args.conversation_manifest)
    errors = validate_conversation_manifest(conversation_manifest, profile)
    if errors:
        print("BLOCKED: conversation manifest mismatch; " + ",".join(errors))
        return 2

    roles = ("customer", "supervisor", "agent")
    credentials = {
        role: (
            os.environ.get(f"CS_API_ACCEPTANCE_{role.upper()}_USERNAME", ""),
            os.environ.get(f"CS_API_ACCEPTANCE_{role.upper()}_PASSWORD", ""),
        )
        for role in roles
    }
    missing_roles = missing_synthetic_credentials(profile["runId"], credentials)
    if missing_roles:
        print(
            "BLOCKED: missing dedicated synthetic credentials for "
            + ",".join(missing_roles)
        )
        return 2
    try:
        result = run_flow(
            profile,
            attestation,
            conversation_manifest,
            credentials,
            offer_wait_seconds=args.offer_wait_seconds,
        )
    except SmokeError as exc:
        print(f"FAIL: {exc}")
        return 1
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
