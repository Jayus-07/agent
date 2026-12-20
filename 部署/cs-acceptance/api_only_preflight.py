"""客服 API-only 验收配置的纯离线门禁；不连网络、Docker 或数据库。"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

SHA_RE = re.compile(r"^[0-9a-f]{40}$")
GHCR_IMAGE_RE = re.compile(r"^ghcr\.io/[a-z0-9._/-]+@sha256:[0-9a-f]{64}$")
INFRA_IMAGE_PREFIXES = {
    "apisix": "apache/apisix@sha256:",
    "postgres": "pgvector/pgvector@sha256:",
    "redis": "redis@sha256:",
    "pgbouncer": "edoburu/pgbouncer@sha256:",
}
RUN_ID_RE = re.compile(r"^cs-api-[a-z0-9][a-z0-9-]{3,48}$")
PROJECT_RE = re.compile(r"^cs-api-acceptance-[a-z0-9][a-z0-9_-]{3,55}$")
API_SERVICES = {"apisix", "app"}
WORKER_SERVICES = {"cs-dispatcher", "maintenance-worker", "beat"}
DATA_SERVICES = {"postgres", "redis", "auth-redis", "redis-broker", "pgbouncer"}
REQUIRED_CONTROLS = {
    "modelCallsDisabled",
    "paidModelCallsDisabled",
    "noModelProvidersConfigured",
    "realRefundsDisabled",
    "externalCallbacksDisabled",
    "noSeedData",
    "dedicatedDatabase",
    "dedicatedRedis",
    "dedicatedQueue",
    "normalLoginRequired",
    "tenantProvisionedThroughNormalFlow",
    "schemaMatchesRelease",
}
DISK_IMAGE_ROLES = ("backend", "apisix", "postgres", "redis", "pgbouncer")
REPO_ROOT = Path(__file__).resolve().parents[2]
API_ONLY_COMPOSE = Path("部署/cs-acceptance/docker-compose.api-only.yml")
ACCEPTANCE_COMPOSE = Path("部署/cs-acceptance/docker-compose.acceptance.yml")


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _keys(value: dict[str, Any], expected: set[str], path: str) -> list[str]:
    if set(value) == expected:
        return []
    return [f"{path}.keys"]


def _pinned_image(value: Any, prefix: str) -> bool:
    if not isinstance(value, str) or not value.startswith(prefix):
        return False
    digest = value[len(prefix) :]
    return re.fullmatch(r"[0-9a-f]{64}", digest) is not None and set(digest) != {"0"}


def _matches_service_list(value: Any, expected: set[str]) -> bool:
    return (
        isinstance(value, list)
        and len(value) == len(expected)
        and all(type(item) is str for item in value)
        and set(value) == expected
    )


def _loopback_api_url(value: Any) -> tuple[bool, int | None]:
    if not isinstance(value, str) or not value:
        return False, None
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        return False, None
    valid = (
        parsed.scheme == "http"
        and parsed.hostname == "127.0.0.1"
        and parsed.username is None
        and parsed.password is None
        and port is not None
        and 1024 <= port <= 65535
        and parsed.path.rstrip("/") == "/api"
        and not parsed.query
        and not parsed.fragment
    )
    return valid, port if valid else None


def validate_profile(profile: Any, repo_root: Path) -> list[str]:
    """验证 API-only profile，只返回字段名，不输出配置值。"""
    errors: list[str] = []
    root = _mapping(profile)
    expected_root_keys = {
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
    }
    errors.extend(_keys(root, expected_root_keys, "profile"))
    if root.get("schemaVersion") != 1 or root.get("mode") != "api-only":
        errors.append("schemaVersion/mode")

    run_id = root.get("runId")
    project_name = root.get("projectName")
    if not isinstance(run_id, str) or RUN_ID_RE.fullmatch(run_id) is None:
        errors.append("runId")
    if (
        not isinstance(project_name, str)
        or PROJECT_RE.fullmatch(project_name) is None
        or not isinstance(run_id, str)
        or project_name != f"cs-api-acceptance-{run_id}"
    ):
        errors.append("projectName")
    if (
        root.get("classification") != "isolated-test"
        or root.get("production") is not False
    ):
        errors.append("classification/production")

    host = _mapping(root.get("host"))
    errors.extend(
        _keys(
            host,
            {
                "dedicated",
                "cpuCores",
                "memoryMiB",
                "availableMemoryMiB",
                "availableDiskMiB",
            },
            "host",
        )
    )
    if host.get("dedicated") is not True:
        errors.append("host.dedicated")
    if type(host.get("cpuCores")) is not int or host["cpuCores"] < 4:
        errors.append("host.cpuCores")
    if type(host.get("memoryMiB")) is not int or host["memoryMiB"] < 8192:
        errors.append("host.memoryMiB")
    if (
        type(host.get("availableMemoryMiB")) is not int
        or host["availableMemoryMiB"] < 512
    ):
        errors.append("host.availableMemoryMiB")
    if type(host.get("availableDiskMiB")) is not int or host["availableDiskMiB"] <= 0:
        errors.append("host.availableDiskMiB")

    endpoint = _mapping(root.get("endpoint"))
    errors.extend(
        _keys(
            endpoint,
            {
                "transport",
                "baseUrl",
                "localBindAddress",
                "localPort",
                "remoteBindAddress",
                "remotePort",
                "targetService",
            },
            "endpoint",
        )
    )
    is_loopback, url_port = _loopback_api_url(endpoint.get("baseUrl"))
    if not is_loopback:
        errors.append("endpoint.baseUrl")
    if endpoint.get("transport") != "ssh-local-forward":
        errors.append("endpoint.transport")
    if endpoint.get("localBindAddress") != "127.0.0.1":
        errors.append("endpoint.localBindAddress")
    if endpoint.get("remoteBindAddress") != "127.0.0.1":
        errors.append("endpoint.remoteBindAddress")
    if endpoint.get("targetService") != "apisix":
        errors.append("endpoint.targetService")
    for name in ("localPort", "remotePort"):
        value = endpoint.get(name)
        if type(value) is not int or not 1024 <= value <= 65535:
            errors.append(f"endpoint.{name}")
    if url_port is not None and endpoint.get("localPort") != url_port:
        errors.append("endpoint.localPortMismatch")
    if endpoint.get("remotePort") != 4380:
        errors.append("endpoint.remotePort")

    release = _mapping(root.get("release"))
    errors.extend(
        _keys(
            release,
            {
                "sourceSha",
                "backendImage",
                "backendSourceSha",
                "gatewayConfigSourceSha",
                "gatewayConfigSourceFileSha256",
                "gatewayConfigFile",
                "gatewayConfigFileSha256",
                "gatewayBaseImage",
            },
            "release",
        )
    )
    source_sha = release.get("sourceSha")
    if (
        not isinstance(source_sha, str)
        or SHA_RE.fullmatch(source_sha) is None
        or set(source_sha) == {"0"}
    ):
        errors.append("release.sourceSha")
    if not isinstance(release.get("backendImage"), str) or not GHCR_IMAGE_RE.fullmatch(
        release["backendImage"]
    ):
        errors.append("release.backendImage")
    if release.get("backendSourceSha") != source_sha:
        errors.append("release.backendSourceSha")
    if release.get("gatewayConfigSourceSha") != source_sha:
        errors.append("release.gatewayConfigSourceSha")
    source_config_path = repo_root / "apisix" / "apisix.yaml"
    try:
        source_config_hash = hashlib.sha256(source_config_path.read_bytes()).hexdigest()
    except OSError:
        errors.append("release.gatewayConfigSourceFileSha256")
    else:
        if release.get("gatewayConfigSourceFileSha256") != source_config_hash:
            errors.append("release.gatewayConfigSourceFileSha256")
    gateway_path = release.get("gatewayConfigFile")
    if not isinstance(gateway_path, str) or not Path(gateway_path).is_absolute():
        errors.append("release.gatewayConfigFile")
    else:
        try:
            resolved_gateway_path = Path(gateway_path).resolve(strict=True)
        except (OSError, RuntimeError, ValueError):
            errors.append("release.gatewayConfigFileReadable")
        else:
            try:
                resolved_gateway_path.relative_to(repo_root.resolve())
            except ValueError:
                try:
                    gateway_bytes = resolved_gateway_path.read_bytes()
                    gateway_text = gateway_bytes.decode("utf-8")
                except (OSError, UnicodeError):
                    errors.append("release.gatewayConfigFileReadable")
                else:
                    tenant_id = _mapping(root.get("tenant")).get("tenantId")
                    mapped_tenants = re.findall(
                        r'(?m)^\s*X-Tenant-Id:\s*"([^"]+)"\s*$', gateway_text
                    )
                    if (
                        not isinstance(tenant_id, str)
                        or len(mapped_tenants) != 3
                        or set(mapped_tenants) != {tenant_id}
                    ):
                        errors.append("release.gatewayConfigFile.tenantRoutes")
                    expected_hash = release.get("gatewayConfigFileSha256")
                    actual_hash = hashlib.sha256(gateway_bytes).hexdigest()
                    if expected_hash != actual_hash:
                        errors.append("release.gatewayConfigFileSha256")
            else:
                errors.append("release.gatewayConfigFile")
    if not _pinned_image(
        release.get("gatewayBaseImage"), INFRA_IMAGE_PREFIXES["apisix"]
    ):
        errors.append("release.gatewayBaseImage")

    infra = _mapping(root.get("infrastructureImages"))
    errors.extend(
        _keys(infra, {"postgres", "redis", "pgbouncer"}, "infrastructureImages")
    )
    for name in ("postgres", "redis", "pgbouncer"):
        if not _pinned_image(infra.get(name), INFRA_IMAGE_PREFIXES[name]):
            errors.append(f"infrastructureImages.{name}")

    tenant = _mapping(root.get("tenant"))
    errors.extend(
        _keys(
            tenant,
            {"tenantId", "gatewayInjectedTenantId", "normalProvisioning"},
            "tenant",
        )
    )
    tenant_id = tenant.get("tenantId")
    if (
        not isinstance(tenant_id, str)
        or tenant_id == "default"
        or not isinstance(run_id, str)
        or not tenant_id.startswith(run_id)
    ):
        errors.append("tenant.tenantId")
    if tenant.get("gatewayInjectedTenantId") != tenant_id:
        errors.append("tenant.gatewayInjectedTenantId")
    if tenant.get("normalProvisioning") is not True:
        errors.append("tenant.normalProvisioning")

    namespaces = _mapping(root.get("namespaces"))
    namespace_names = {"database", "cacheRedis", "authRedis", "queue"}
    errors.extend(_keys(namespaces, namespace_names, "namespaces"))
    namespace_values = [namespaces.get(name) for name in namespace_names]
    if any(not isinstance(value, str) or not value for value in namespace_values):
        errors.append("namespaces.values")
    else:
        normalized = [value.lower() for value in namespace_values]
        if len(set(normalized)) != len(normalized):
            errors.append("namespaces.unique")
        if isinstance(run_id, str) and any(
            not value.startswith(run_id) for value in namespace_values
        ):
            errors.append("namespaces.runIdPrefix")

    services = _mapping(root.get("services"))
    errors.extend(
        _keys(services, {"api", "workers", "data", "publicFrontends"}, "services")
    )
    api_services = services.get("api")
    worker_services = services.get("workers")
    data_services = services.get("data")
    public_frontends = services.get("publicFrontends")
    if not _matches_service_list(api_services, API_SERVICES):
        errors.append("services.api")
    if not _matches_service_list(worker_services, WORKER_SERVICES):
        errors.append("services.workers")
    if not _matches_service_list(data_services, DATA_SERVICES):
        errors.append("services.data")
    if not isinstance(public_frontends, list) or public_frontends:
        errors.append("services.publicFrontends")
    controls = _mapping(root.get("controls"))
    errors.extend(
        _keys(
            controls,
            REQUIRED_CONTROLS | {"businessGatewayMode", "refundRequestMode"},
            "controls",
        )
    )
    for name in REQUIRED_CONTROLS:
        if controls.get(name) is not True:
            errors.append(f"controls.{name}")
    if controls.get("businessGatewayMode") != "sandbox":
        errors.append("controls.businessGatewayMode")
    if controls.get("refundRequestMode") != "sandbox":
        errors.append("controls.refundRequestMode")

    disk = _mapping(root.get("diskBudget"))
    errors.extend(
        _keys(
            disk,
            {"imageUnpackedMiB", "dataAndLogsReserveMiB", "rollbackBackendReserveMiB"},
            "diskBudget",
        )
    )
    image_sizes = _mapping(disk.get("imageUnpackedMiB"))
    errors.extend(
        _keys(image_sizes, set(DISK_IMAGE_ROLES), "diskBudget.imageUnpackedMiB")
    )
    image_refs = {
        "backend": release.get("backendImage"),
        "apisix": release.get("gatewayBaseImage"),
        **{name: infra.get(name) for name in ("postgres", "redis", "pgbouncer")},
    }
    unique_sizes: dict[str, int] = {}
    for name in DISK_IMAGE_ROLES:
        size = image_sizes.get(name)
        if type(size) is not int or size <= 0:
            errors.append(f"diskBudget.imageUnpackedMiB.{name}")
        elif isinstance(image_refs.get(name), str):
            ref = image_refs[name]
            if ref in unique_sizes and unique_sizes[ref] != size:
                errors.append(f"diskBudget.imageUnpackedMiB.{name}.digestMismatch")
            unique_sizes[ref] = size
    data_reserve = disk.get("dataAndLogsReserveMiB")
    rollback_reserve = disk.get("rollbackBackendReserveMiB")
    if type(data_reserve) is not int or data_reserve <= 0:
        errors.append("diskBudget.dataAndLogsReserveMiB")
    backend_size = image_sizes.get("backend")
    if (
        type(rollback_reserve) is not int
        or rollback_reserve <= 0
        or type(backend_size) is not int
        or rollback_reserve < backend_size
    ):
        errors.append("diskBudget.rollbackBackendReserveMiB")
    if all(
        type(image_sizes.get(name)) is int and image_sizes[name] > 0
        for name in DISK_IMAGE_ROLES
    ):
        required_free = sum(unique_sizes.values())
        if type(data_reserve) is int and data_reserve > 0:
            required_free += data_reserve
        if type(rollback_reserve) is int and rollback_reserve > 0:
            required_free += rollback_reserve
        available = host.get("availableDiskMiB")
        if type(available) is int and available < required_free:
            errors.append("host.availableDiskMiB")

    return sorted(set(errors))


def validate_api_only_compose(repo_root: Path) -> list[str]:
    """检查 API-only 与基础客服覆盖层的网络/端口合同。"""
    api_path = repo_root / API_ONLY_COMPOSE
    acceptance_path = repo_root / ACCEPTANCE_COMPOSE
    try:
        api_text = api_path.read_text(encoding="utf-8")
        acceptance_text = acceptance_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return ["compose.apiOnly.unreadable"]

    return validate_api_only_compose_text(api_text, acceptance_text)


def validate_api_only_compose_text(
    text: str, acceptance_text: str = ""
) -> list[str]:
    """纯文本检查 Compose 安全合同，方便离线覆盖缺项分支。"""
    required = (
        "agent-net:\n    internal: true",
        "volumes: !override",
        "${CS_API_ACCEPTANCE_GATEWAY_CONFIG_FILE:?required}:/usr/local/apisix/conf/"
        "apisix.yaml:ro",
        "./apisix/config.yaml:/usr/local/apisix/conf/config.yaml:ro",
        "./apisix/plugins:/usr/local/apisix/custom_plugins/apisix/plugins:ro",
        "networks: !override\n      - agent-net",
        "CS_TIMEOUT_TICKET_SUMMARY_ENABLED=false",
        "profiles: [\"cs-browser-acceptance\"]",
    )
    errors = []
    if any(fragment not in text for fragment in required):
        errors.append("compose.apiOnly.contract")
    if (
        "127.0.0.1:${CS_ACCEPTANCE_GATEWAY_PORT:?required}:9080"
        not in acceptance_text
        or "ports: !override" not in acceptance_text
    ):
        errors.append("compose.apiOnly.loopbackGateway")
    if "0.0.0.0" in text or "frontend:3000" in text:
        errors.append("compose.apiOnly.publicEndpoint")
    for service in ("frontend", "frontend-admin", "frontend-cs"):
        if f"  {service}:\n    profiles: [\"cs-browser-acceptance\"]" not in text:
            errors.append(f"compose.apiOnly.frontend.{service}")
    return sorted(set(errors))


def main() -> int:
    parser = argparse.ArgumentParser(description="客服 API-only 验收 profile 离线预检")
    parser.add_argument("--profile", required=True, type=Path)
    args = parser.parse_args()
    try:
        profile = json.loads(args.profile.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        print("BLOCKED: profile unreadable")
        return 2

    errors = validate_profile(profile, REPO_ROOT)
    errors.extend(validate_api_only_compose(REPO_ROOT))
    if errors:
        print("BLOCKED: API-only profile invalid")
        for error in errors:
            print(f"- {error}")
        return 2

    print("PASS: API-only static profile checks")
    print("NOTE: 未连接服务器；实际镜像、隔离资源、登录及业务链路仍须另验。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
