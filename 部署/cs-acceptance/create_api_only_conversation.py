"""只在隔离 API-only app 容器内创建客服合成空会话。"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping

import api_only_preflight as preflight
import api_only_smoke as smoke

INTERNAL_API_BASE_URL = "http://apisix:9080/api"
ATTEMPT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{7,39}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
EXPECTED_RUNTIME_MARKERS = {
    "CS_API_ACCEPTANCE_MODE": "api-only",
    "CS_API_ACCEPTANCE_IMAGE_KIND": "api-only-isolated",
    "CS_API_ACCEPTANCE_SESSION_FACTORY_ENABLED": "true",
    "CS_API_ACCEPTANCE_PRODUCTION": "false",
    "CS_API_ACCEPTANCE_MODEL_CALLS_DISABLED": "true",
    "CS_API_ACCEPTANCE_NO_MODEL_PROVIDERS": "true",
    "CS_API_ACCEPTANCE_REAL_REFUNDS_DISABLED": "true",
    "CS_API_ACCEPTANCE_EXTERNAL_CALLBACKS_DISABLED": "true",
    "CS_API_ACCEPTANCE_FRONTENDS_DISABLED": "true",
    "CS_API_ACCEPTANCE_INTERNAL_NETWORK_ONLY": "true",
}
PROFILE_KEYSETS = {
    "profile": {
        "schemaVersion",
        "mode",
        "runId",
        "projectName",
        "classification",
        "production",
        "host",
        "endpoint",
        "release",
        "infrastructureImages",
        "tenant",
        "namespaces",
        "services",
        "controls",
        "diskBudget",
    },
    "host": {
        "dedicated",
        "cpuCores",
        "memoryMiB",
        "availableMemoryMiB",
        "availableDiskMiB",
    },
    "endpoint": {
        "transport",
        "baseUrl",
        "localBindAddress",
        "localPort",
        "remoteBindAddress",
        "remotePort",
        "targetService",
    },
    "release": {
        "sourceSha",
        "backendImage",
        "backendSourceSha",
        "gatewayConfigSourceSha",
        "gatewayConfigSourceFileSha256",
        "gatewayConfigFile",
        "gatewayConfigFileSha256",
        "gatewayBaseImage",
    },
    "infrastructureImages": {"postgres", "redis", "pgbouncer"},
    "tenant": {"tenantId", "gatewayInjectedTenantId", "normalProvisioning"},
    "namespaces": {"database", "cacheRedis", "authRedis", "queue"},
    "services": {"api", "workers", "data", "publicFrontends"},
    "controls": preflight.REQUIRED_CONTROLS
    | {"businessGatewayMode", "refundRequestMode"},
    "diskBudget": {
        "imageUnpackedMiB",
        "dataAndLogsReserveMiB",
        "rollbackBackendReserveMiB",
    },
    "diskBudget.imageUnpackedMiB": {
        "backend",
        "apisix",
        "postgres",
        "redis",
        "pgbouncer",
    },
}


class CreationError(RuntimeError):
    """不包含账号口令或连接串的会话创建错误。"""


def validate_creation_target(
    profile: Any,
    attestation: Any,
    environment: Mapping[str, str],
    database_config: Mapping[str, Any],
) -> list[str]:
    """验证会话创建只指向本批隔离 app、租户、网络与数据库。"""
    errors: list[str] = []
    root = profile if isinstance(profile, dict) else {}
    if set(root) != PROFILE_KEYSETS["profile"]:
        errors.append("profile.keys")
    if root.get("schemaVersion") != 1 or root.get("mode") != "api-only":
        errors.append("profile.mode")
    if (
        root.get("classification") != "isolated-test"
        or root.get("production") is not False
    ):
        errors.append("profile.classification")

    run_id = root.get("runId")
    project_name = root.get("projectName")
    if (
        not isinstance(run_id, str)
        or preflight.RUN_ID_RE.fullmatch(run_id) is None
    ):
        errors.append("profile.runId")
    if (
        not isinstance(project_name, str)
        or preflight.PROJECT_RE.fullmatch(project_name) is None
        or project_name != f"cs-api-acceptance-{run_id}"
    ):
        errors.append("profile.projectName")

    release = root.get("release")
    release = release if isinstance(release, dict) else {}
    source_sha = release.get("sourceSha")
    if (
        not isinstance(source_sha, str)
        or preflight.SHA_RE.fullmatch(source_sha) is None
    ):
        errors.append("profile.release.sourceSha")
    elif set(source_sha) == {"0"}:
        errors.append("profile.release.sourceSha")
    if release.get("backendSourceSha") != source_sha:
        errors.append("profile.release.backendSourceSha")
    if release.get("gatewayConfigSourceSha") != source_sha:
        errors.append("profile.release.gatewayConfigSourceSha")
    if (
        not isinstance(release.get("backendImage"), str)
        or not preflight.GHCR_IMAGE_RE.fullmatch(release["backendImage"])
        or set(release["backendImage"].split("sha256:")[-1]) == {"0"}
    ):
        errors.append("profile.release.backendImage")
    for name in (
        "gatewayConfigSourceFileSha256",
        "gatewayConfigFileSha256",
    ):
        digest = release.get(name)
        if not isinstance(digest, str) or SHA256_RE.fullmatch(digest) is None:
            errors.append(f"profile.release.{name}")
    gateway_config_file = release.get("gatewayConfigFile")
    if (
        not isinstance(gateway_config_file, str)
        or not Path(gateway_config_file).is_absolute()
    ):
        errors.append("profile.release.gatewayConfigFile")

    tenant = root.get("tenant")
    tenant = tenant if isinstance(tenant, dict) else {}
    tenant_id = tenant.get("tenantId")
    if (
        not isinstance(run_id, str)
        or not isinstance(tenant_id, str)
        or tenant_id != run_id
        or tenant_id == "default"
        or tenant.get("gatewayInjectedTenantId") != tenant_id
        or tenant.get("normalProvisioning") is not True
    ):
        errors.append("profile.tenant")

    namespaces = root.get("namespaces")
    namespaces = namespaces if isinstance(namespaces, dict) else {}
    namespace_keys = {"database", "cacheRedis", "authRedis", "queue"}
    namespace_values = [namespaces.get(name) for name in namespace_keys]
    if (
        set(namespaces) != namespace_keys
        or any(not isinstance(value, str) or not value for value in namespace_values)
        or len({value.lower() for value in namespace_values if isinstance(value, str)})
        != len(namespace_keys)
        or not isinstance(run_id, str)
        or any(
            not isinstance(value, str) or not value.startswith(run_id)
            for value in namespace_values
        )
    ):
        errors.append("profile.namespaces")

    host = root.get("host")
    host = host if isinstance(host, dict) else {}
    if (
        host.get("dedicated") is not True
        or type(host.get("cpuCores")) is not int
        or host["cpuCores"] < 4
        or type(host.get("memoryMiB")) is not int
        or host["memoryMiB"] < 8192
        or type(host.get("availableMemoryMiB")) is not int
        or host["availableMemoryMiB"] < 512
        or type(host.get("availableDiskMiB")) is not int
        or host["availableDiskMiB"] <= 0
    ):
        errors.append("profile.host")

    endpoint = root.get("endpoint")
    endpoint = endpoint if isinstance(endpoint, dict) else {}
    loopback, url_port = preflight._loopback_api_url(endpoint.get("baseUrl"))
    if (
        not loopback
        or endpoint.get("transport") != "ssh-local-forward"
        or endpoint.get("localBindAddress") != "127.0.0.1"
        or endpoint.get("remoteBindAddress") != "127.0.0.1"
        or endpoint.get("targetService") != "apisix"
        or type(endpoint.get("localPort")) is not int
        or endpoint.get("localPort") != url_port
        or endpoint.get("remotePort") != 4380
    ):
        errors.append("profile.endpoint")

    services = root.get("services")
    services = services if isinstance(services, dict) else {}
    if (
        not preflight._matches_service_list(
            services.get("api"), preflight.API_SERVICES
        )
        or not preflight._matches_service_list(
            services.get("workers"), preflight.WORKER_SERVICES
        )
        or not preflight._matches_service_list(
            services.get("data"), preflight.DATA_SERVICES
        )
        or services.get("publicFrontends") != []
    ):
        errors.append("profile.services")

    controls = root.get("controls")
    controls = controls if isinstance(controls, dict) else {}
    if (
        any(controls.get(name) is not True for name in preflight.REQUIRED_CONTROLS)
        or controls.get("businessGatewayMode") != "sandbox"
        or controls.get("refundRequestMode") != "sandbox"
    ):
        errors.append("profile.controls")

    section_values = {
        "host": host,
        "endpoint": endpoint,
        "release": release,
        "infrastructureImages": root.get("infrastructureImages"),
        "tenant": tenant,
        "namespaces": namespaces,
        "services": services,
        "controls": controls,
        "diskBudget": root.get("diskBudget"),
    }
    for name, expected_keys in PROFILE_KEYSETS.items():
        if name == "profile" or name == "diskBudget.imageUnpackedMiB":
            continue
        value = section_values.get(name)
        if not isinstance(value, dict) or set(value) != expected_keys:
            errors.append(f"profile.{name}.keys")
    disk_budget = root.get("diskBudget")
    if isinstance(disk_budget, dict):
        image_sizes = disk_budget.get("imageUnpackedMiB")
        if (
            not isinstance(image_sizes, dict)
            or set(image_sizes) != PROFILE_KEYSETS["diskBudget.imageUnpackedMiB"]
        ):
            errors.append("profile.diskBudget.imageUnpackedMiB.keys")
        elif (
            any(type(size) is not int or size <= 0 for size in image_sizes.values())
            or type(disk_budget.get("dataAndLogsReserveMiB")) is not int
            or disk_budget["dataAndLogsReserveMiB"] < 0
            or type(disk_budget.get("rollbackBackendReserveMiB")) is not int
            or disk_budget["rollbackBackendReserveMiB"] < 0
            or sum(image_sizes.values())
            + disk_budget.get("dataAndLogsReserveMiB", 0)
            + disk_budget.get("rollbackBackendReserveMiB", 0)
            > host.get("availableDiskMiB", 0)
        ):
            errors.append("profile.diskBudget")

    infrastructure_images = root.get("infrastructureImages")
    infrastructure_images = (
        infrastructure_images if isinstance(infrastructure_images, dict) else {}
    )
    for name in ("postgres", "redis", "pgbouncer"):
        prefix = preflight.INFRA_IMAGE_PREFIXES[name]
        if not preflight._pinned_image(infrastructure_images.get(name), prefix):
            errors.append(f"profile.infrastructureImages.{name}")
    if not preflight._pinned_image(
        release.get("gatewayBaseImage"), preflight.INFRA_IMAGE_PREFIXES["apisix"]
    ):
        errors.append("profile.release.gatewayBaseImage")

    errors.extend(smoke.validate_attestation(attestation, root))
    for name, expected in EXPECTED_RUNTIME_MARKERS.items():
        if environment.get(name) != expected:
            errors.append(f"runtime.{name}")

    expected_runtime = {
        "CS_API_ACCEPTANCE_RUN_ID": run_id,
        "CS_API_ACCEPTANCE_PROJECT_NAME": project_name,
        "GIT_COMMIT": source_sha,
        "CS_API_ACCEPTANCE_SOURCE_SHA": source_sha,
        "CS_API_ACCEPTANCE_BACKEND_IMAGE": release.get("backendImage"),
        "CS_API_ACCEPTANCE_GATEWAY_CONFIG_SHA256": release.get(
            "gatewayConfigFileSha256"
        ),
        "CS_API_ACCEPTANCE_TENANT_ID": tenant_id,
        "CS_API_ACCEPTANCE_DATABASE_NAMESPACE": namespaces.get("database"),
        "CS_API_ACCEPTANCE_CACHE_REDIS_NAMESPACE": namespaces.get("cacheRedis"),
        "CS_API_ACCEPTANCE_AUTH_REDIS_NAMESPACE": namespaces.get("authRedis"),
        "CS_API_ACCEPTANCE_QUEUE_NAMESPACE": namespaces.get("queue"),
    }
    for name, expected in expected_runtime.items():
        if not expected or environment.get(name) != expected:
            errors.append(f"runtime.{name}")

    db_config = database_config if isinstance(database_config, Mapping) else {}
    db_host = db_config.get("host")
    db_port = db_config.get("port")
    db_name = db_config.get("dbname")
    if db_host not in {"postgres", "pgbouncer"}:
        errors.append("database.host")
    if (
        (db_host == "postgres" and db_port != 5432)
        or (db_host == "pgbouncer" and db_port != 6432)
    ):
        errors.append("database.port")
    if db_name != "agent_memory":
        errors.append("database.name")
    if environment.get("CS_API_ACCEPTANCE_DATABASE_HOST") != db_host:
        errors.append("runtime.CS_API_ACCEPTANCE_DATABASE_HOST")
    if environment.get("CS_API_ACCEPTANCE_DATABASE_NAME") != db_name:
        errors.append("runtime.CS_API_ACCEPTANCE_DATABASE_NAME")
    return sorted(set(errors))


def _conversation_id(run_id: str, attempt_id: str) -> str:
    digest = hashlib.sha256(f"{run_id}\0{attempt_id}".encode("utf-8")).hexdigest()
    return f"csapi-{digest[:24]}"


def _verified_user_id(user_info: Any, run_id: str) -> str:
    if not isinstance(user_info, dict):
        raise CreationError("customer-login-response-invalid")
    expected_username = f"{run_id}-customer"
    user_id = user_info.get("userId")
    if user_info.get("username") != expected_username:
        raise CreationError("customer-identity-mismatch")
    if user_info.get("tenantId") != run_id:
        raise CreationError("customer-tenant-mismatch")
    if user_info.get("csRole") is not None:
        raise CreationError("customer-role-mismatch")
    if type(user_id) not in (str, int) or not str(user_id).strip():
        raise CreationError("customer-user-id-missing")
    return str(user_id)


async def create_synthetic_conversation(
    profile: dict[str, Any],
    attestation: dict[str, Any],
    environment: Mapping[str, str],
    database_config: Mapping[str, Any],
    attempt_id: str,
    *,
    login: Callable[..., Any] | None = None,
    session_factory: Callable[[], Any] | None = None,
    manager_class: type | None = None,
    handling_mode: Any = None,
) -> dict[str, Any]:
    """用正常登录身份和 ConversationManager 建立一条无消息 AI 会话。"""
    if (
        not isinstance(attempt_id, str)
        or ATTEMPT_ID_RE.fullmatch(attempt_id) is None
    ):
        raise CreationError("attempt-id-invalid")
    errors = validate_creation_target(
        profile,
        attestation,
        environment,
        database_config,
    )
    if errors:
        raise CreationError("target-blocked:" + ",".join(errors))

    run_id = profile["runId"]
    username = environment.get("CS_API_ACCEPTANCE_CUSTOMER_USERNAME", "")
    password = environment.get("CS_API_ACCEPTANCE_CUSTOMER_PASSWORD", "")
    if username != f"{run_id}-customer" or not password:
        raise CreationError("customer-synthetic-credentials-required")
    login_func = login or smoke._login
    try:
        token, user_info, _trace_id = login_func(
            INTERNAL_API_BASE_URL,
            run_id,
            "customer",
            username,
            password,
        )
    except smoke.SmokeError as exc:
        raise CreationError("customer-normal-login-failed") from exc
    if not isinstance(token, str) or not token:
        raise CreationError("customer-login-response-invalid")
    user_id = _verified_user_id(user_info, run_id)
    tenant_id = profile["tenant"]["tenantId"]
    conversation_id = _conversation_id(run_id, attempt_id)

    if session_factory is None or manager_class is None or handling_mode is None:
        from backend.customer_service.managers.conversation_manager import (
            ConversationManager,
        )
        from backend.customer_service.state_machine import HandlingMode
        from backend.memory.database import AsyncSessionLocal

        session_factory = session_factory or AsyncSessionLocal
        manager_class = manager_class or ConversationManager
        handling_mode = handling_mode or HandlingMode.AI

    async with session_factory() as session:
        async with session.begin():
            manager = manager_class(session)
            if await manager.get(conversation_id) is not None:
                raise CreationError("synthetic-conversation-id-already-exists")
            created = await manager.create(
                user_id=user_id,
                tenant_id=tenant_id,
                conversation_id=conversation_id,
                channel="web",
                handling_mode=handling_mode,
            )
            if (
                created.user_id != user_id
                or created.tenant_id != tenant_id
                or created.conversation_id != conversation_id
                or created.conversation_status != "open"
                or created.handling_mode != "ai"
            ):
                raise CreationError("conversation-create-verification-failed")

    async with session_factory() as session:
        manager = manager_class(session)
        persisted = await manager.get_by_owner(
            conversation_id,
            user_id,
            tenant_id,
        )
        if (
            persisted is None
            or persisted.conversation_status != "open"
            or persisted.handling_mode != "ai"
        ):
            raise CreationError("conversation-persistence-verification-failed")

    created_at = getattr(persisted, "created_at", None)
    if isinstance(created_at, datetime):
        created_at = created_at.isoformat()
    if not isinstance(created_at, str) or not created_at:
        raise CreationError("conversation-created-at-missing")
    return {
        "schemaVersion": 1,
        "kind": "cs-api-only-synthetic-conversation",
        "runId": run_id,
        "projectName": profile["projectName"],
        "sourceSha": profile["release"]["sourceSha"],
        "backendImage": profile["release"]["backendImage"],
        "gatewayConfigSha256": profile["release"]["gatewayConfigFileSha256"],
        "tenantId": tenant_id,
        "conversationId": conversation_id,
        "attemptId": attempt_id,
        "customerUserIdSha256": hashlib.sha256(
            user_id.encode("utf-8")
        ).hexdigest(),
        "conversationStatus": "open",
        "handlingMode": "ai",
        "createdBy": "ConversationManager.create",
        "createdAt": created_at,
    }


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise CreationError("json-file-unreadable") from None
    if not isinstance(value, dict):
        raise CreationError("json-file-invalid")
    return value


def main() -> int:
    parser = argparse.ArgumentParser(description="隔离客服 API-only 合成会话创建")
    parser.add_argument("--profile", required=True, type=Path)
    parser.add_argument("--attestation", required=True, type=Path)
    parser.add_argument("--attempt-id", required=True)
    parser.add_argument("--execute", action="store_true", help="显式允许创建合成会话")
    args = parser.parse_args()
    try:
        profile = _read_json(args.profile)
        attestation = _read_json(args.attestation)
    except CreationError as exc:
        print(f"BLOCKED: {exc}")
        return 2

    if not args.execute:
        errors = smoke.validate_attestation(attestation, profile)
        if errors:
            print("BLOCKED: attestation mismatch; " + ",".join(errors))
            return 2
        if ATTEMPT_ID_RE.fullmatch(args.attempt_id) is None:
            print("BLOCKED: attempt-id-invalid")
            return 2
        print("DRY-RUN: 未登录、未连接数据库、未创建会话；需明确指定 --execute。")
        return 0

    try:
        from backend.config import DB_CONFIG, pooled_pg_target

        database_config = pooled_pg_target(DB_CONFIG)
        manifest = asyncio.run(
            create_synthetic_conversation(
                profile,
                attestation,
                os.environ,
                database_config,
                args.attempt_id,
            )
        )
    except CreationError as exc:
        print(f"BLOCKED: {exc}")
        return 2
    except Exception:
        print("FAIL: conversation-create-failed")
        return 1
    print(json.dumps(manifest, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
