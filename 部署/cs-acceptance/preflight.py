"""离线检查客服隔离验收配置；不连接 Docker、服务器、数据库或模型。"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

SHA_RE = re.compile(r"^[0-9a-f]{40}$")
IMAGE_RE = re.compile(r"^ghcr\.io/[^\s@]+@sha256:[0-9a-f]{64}$")
INFRA_IMAGE_PREFIXES = {
    "apisix": "apache/apisix@sha256:",
    "postgres": "pgvector/pgvector@sha256:",
    "redis": "redis@sha256:",
    "pgbouncer": "edoburu/pgbouncer@sha256:",
}
RUN_ID_RE = re.compile(r"^cs-e2e-[a-z0-9-]{4,48}$")
PROJECT_RE = re.compile(r"^cs-acceptance-[a-z0-9][a-z0-9_-]{3,55}$")
IMAGE_NAMES = ("backend", "frontend", "admin", "cs")
NAMESPACE_NAMES = ("database", "redis", "runtime", "queue")
PORT_RESET_SERVICES = (
    "app",
    "rag-service",
    "business-mock",
    "postgres",
    "kafka",
    "ollama",
    "prometheus",
    "grafana",
    "alertmanager",
    "alert-bridge",
    "tempo",
    "loki",
    "redis-exporter",
    "redis-broker-exporter",
    "postgres-exporter",
    "celery-exporter",
    "redis",
    "redis-broker",
    "pgbouncer",
    "beat",
    "db-migrate",
    "pg-backup",
    "mcp-12306",
)
LOOPBACK_BINDINGS = (
    "127.0.0.1:${CS_ACCEPTANCE_GATEWAY_PORT:?required}:9080",
    "127.0.0.1:${CS_ACCEPTANCE_CUSTOMER_PORT:?required}:3000",
    "127.0.0.1:${CS_ACCEPTANCE_ADMIN_PORT:?required}:3000",
    "127.0.0.1:${CS_ACCEPTANCE_AGENT_PORT:?required}:3000",
)
REQUIRED_CONTROLS = (
    "paidModelCallsDisabled",
    "modelCallsDisabled",
    "noModelProvidersConfigured",
    "realRefundsDisabled",
    "externalCallbacksDisabled",
    "noSeedData",
    "tenantCreatedThroughNormalFlow",
)
RUNTIME_ENV_ALLOWED_KEYS = {"ENV_MODE", "LOG_FORMAT"}


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _compose_service_body(compose_text: str, service_name: str) -> str | None:
    service_match = re.search(
        rf"(?ms)^  {re.escape(service_name)}:\n(?P<body>.*?)(?=^  [a-z0-9_-]+:\n|\Z)",
        compose_text,
    )
    return service_match.group("body") if service_match else None


def _overridden_networks(service_body: str) -> list[str]:
    network_match = re.search(
        r"(?ms)^    networks: !override\n(?P<body>(?:^      - [a-z0-9_-]+\n?)+)",
        service_body,
    )
    return re.findall(r"(?m)^      - ([a-z0-9_-]+)$", network_match.group("body")) if network_match else []


def _https_origin(value: Any) -> tuple[str, str] | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = urlsplit(value)
        valid = (
            parsed.scheme == "https"
            and parsed.hostname
            and not parsed.username
            and not parsed.password
            and parsed.port in (None, 443)
            and parsed.path in ("", "/")
            and not parsed.query
            and not parsed.fragment
        )
    except ValueError:
        return None
    if not valid:
        return None
    return value.rstrip("/"), parsed.hostname.lower().rstrip(".")


def _outside_repo_path(value: Any, repo_root: Path, *, directory: bool = False) -> bool:
    if not isinstance(value, str) or not Path(value).is_absolute():
        return False
    path = Path(value)
    try:
        resolved = path.resolve(strict=True)
    except ValueError:
        return False
    except (OSError, RuntimeError):
        return False
    try:
        resolved.relative_to(repo_root.resolve())
        return False
    except ValueError:
        return resolved.is_dir() if directory else resolved.is_file()


def _read_env_without_logging(pathname: str) -> dict[str, str] | None:
    """读取 env 仅用于比较所需键；绝不返回给日志或错误信息。"""
    try:
        lines = Path(pathname).read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return None
    values: dict[str, str] = {}
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def validate_profile(profile: Any, repo_root: Path, compose_overlay: Path) -> list[str]:
    """检查不含秘密值的验收清单，返回可直接修正的字段名。"""
    errors: list[str] = []
    root = _mapping(profile)
    if root.get("schemaVersion") != 2:
        errors.append("schemaVersion")

    run_id = root.get("runId")
    project_name = root.get("projectName")
    if not isinstance(run_id, str) or not RUN_ID_RE.fullmatch(run_id):
        errors.append("runId")
    if (
        not isinstance(project_name, str)
        or not PROJECT_RE.fullmatch(project_name)
        or not isinstance(run_id, str)
        or project_name != f"cs-acceptance-{run_id}"
    ):
        errors.append("projectName")

    if root.get("classification") != "isolated-test" or root.get("production") is not False:
        errors.append("classification/production")

    host = _mapping(root.get("host"))
    if host.get("dedicated") is not True:
        errors.append("host.dedicated")
    if not isinstance(host.get("cpuCores"), (int, float)) or host["cpuCores"] < 4:
        errors.append("host.cpuCores")
    if not isinstance(host.get("memoryMiB"), int) or host["memoryMiB"] < 8192:
        errors.append("host.memoryMiB")
    if type(host.get("availableMemoryMiB")) is not int or host["availableMemoryMiB"] < 512:
        errors.append("host.availableMemoryMiB")

    domains = _mapping(root.get("domains"))
    domain_names = ("customer", "agent", "gateway", "admin")
    origins: dict[str, tuple[str, str]] = {}
    for name in domain_names:
        parsed = _https_origin(domains.get(f"{name}Origin"))
        if parsed is None or "." not in parsed[1]:
            errors.append(f"domains.{name}Origin")
        else:
            origins[name] = parsed
    hostnames = [host_value for _, host_value in origins.values()]
    if len(set(hostnames)) != len(domain_names):
        errors.append("domains.uniqueOrigins")

    ports = _mapping(root.get("ports"))
    port_values = [ports.get(name) for name in ("customer", "admin", "agent", "gateway")]
    if any(not isinstance(value, int) or value < 1024 or value > 65535 for value in port_values):
        errors.append("ports.range")
    elif len(set(port_values)) != len(port_values):
        errors.append("ports.unique")

    production_hosts = domains.get("productionHostnames")
    if not isinstance(production_hosts, list) or not production_hosts:
        errors.append("domains.productionHostnames")
        production_hosts = []
    valid_production_hosts = [
        value for value in production_hosts if isinstance(value, str) and "." in value.strip().strip(".")
    ]
    if len(valid_production_hosts) != len(production_hosts):
        errors.append("domains.productionHostnames")
    normalized_production = [value.lower().rstrip(".") for value in valid_production_hosts]
    for host_value in hostnames:
        if any(host_value == blocked or host_value.endswith(f".{blocked}") for blocked in normalized_production):
            errors.append("domains.productionHostnamesOverlap")
            break

    namespaces = _mapping(root.get("namespaces"))
    namespace_values = [namespaces.get(name) for name in NAMESPACE_NAMES]
    if any(not isinstance(value, str) or not value for value in namespace_values):
        errors.append("namespaces")
    else:
        normalized = [value.lower() for value in namespace_values]
        if len(set(normalized)) != len(normalized):
            errors.append("namespaces.unique")
        if isinstance(run_id, str) and any(not value.startswith(run_id) for value in namespace_values):
            errors.append("namespaces.runIdPrefix")

    controls = _mapping(root.get("controls"))
    for name in REQUIRED_CONTROLS:
        if controls.get(name) is not True:
            errors.append(f"controls.{name}")
    if controls.get("businessGatewayMode") != "sandbox":
        errors.append("controls.businessGatewayMode")
    if controls.get("refundRequestMode") != "sandbox":
        errors.append("controls.refundRequestMode")

    release = _mapping(root.get("release"))
    source_sha = release.get("sourceSha")
    if not isinstance(source_sha, str) or not SHA_RE.fullmatch(source_sha):
        errors.append("release.sourceSha")
    if release.get("gatewayConfigSha") != source_sha:
        errors.append("release.gatewayConfigSha")
    images = _mapping(release.get("images"))
    for name in IMAGE_NAMES:
        image = _mapping(images.get(name))
        if not isinstance(image.get("ref"), str) or not IMAGE_RE.fullmatch(image["ref"]):
            errors.append(f"release.images.{name}.ref")
        if image.get("sourceSha") != source_sha:
            errors.append(f"release.images.{name}.sourceSha")

    infra_images = _mapping(root.get("infrastructureImages"))
    for name, prefix in INFRA_IMAGE_PREFIXES.items():
        value = infra_images.get(name)
        if (
            not isinstance(value, str)
            or not value.startswith(prefix)
            or not re.fullmatch(r"[0-9a-f]{64}", value[len(prefix) :])
        ):
            errors.append(f"infrastructureImages.{name}")

    image_bases = {
        image["ref"].split("@", 1)[0]
        for name in IMAGE_NAMES
        if isinstance((image := _mapping(images.get(name))).get("ref"), str) and IMAGE_RE.fullmatch(image["ref"])
    }
    if len(image_bases) != 1:
        errors.append("release.images.commonRepository")

    builds = _mapping(release.get("buildOrigins"))
    expected_customer = origins.get("customer", (None, ""))[0]
    expected_admin = origins.get("admin", (None, ""))[0]
    expected_cs = origins.get("agent", (None, ""))[0]
    gateway_host = origins.get("gateway", (None, ""))[1]
    expected_ws = f"wss://{gateway_host}" if gateway_host else None
    if builds.get("customerOrigin") != expected_customer:
        errors.append("release.buildOrigins.customerOrigin")
    if builds.get("customerAdminUrl") != expected_admin:
        errors.append("release.buildOrigins.customerAdminUrl")
    if builds.get("customerCsUrl") != expected_cs:
        errors.append("release.buildOrigins.customerCsUrl")
    agent_ws_origin = builds.get("agentWsOrigin")
    if not isinstance(agent_ws_origin, str) or agent_ws_origin.rstrip("/") != expected_ws:
        errors.append("release.buildOrigins.agentWsOrigin")

    paths = _mapping(root.get("paths"))
    for name in ("composeEnvFile", "runtimeEnvFile", "releaseManifestFile"):
        if not _outside_repo_path(paths.get(name), repo_root):
            errors.append(f"paths.{name}")
    if isinstance(paths.get("composeEnvFile"), str) and isinstance(paths.get("runtimeEnvFile"), str):
        try:
            if Path(paths["composeEnvFile"]).resolve(strict=True) == Path(paths["runtimeEnvFile"]).resolve(strict=True):
                errors.append("paths.envFilesMustDiffer")
        except (OSError, RuntimeError, ValueError):
            pass
    if not _outside_repo_path(paths.get("evalRunsHostDir"), repo_root, directory=True):
        errors.append("paths.evalRunsHostDir")
    release_manifest = None
    if isinstance(paths.get("releaseManifestFile"), str):
        try:
            release_manifest = json.loads(Path(paths["releaseManifestFile"]).read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            errors.append("paths.releaseManifestReadable")
    manifest = _mapping(release_manifest)
    manifest_images = _mapping(manifest.get("images"))
    manifest_sources = _mapping(manifest.get("imageSources"))
    manifest_tags = _mapping(manifest.get("tags"))
    manifest_sizes = _mapping(manifest.get("imageSizesBytes"))
    if manifest.get("commit") != source_sha:
        errors.append("releaseManifest.commit")
    if manifest.get("acceptanceRunId") != run_id:
        errors.append("releaseManifest.acceptanceRunId")
    if manifest.get("gatewayConfigSha") != release.get("gatewayConfigSha"):
        errors.append("releaseManifest.gatewayConfigSha")
    manifest_infra = _mapping(manifest.get("infrastructureImages"))
    manifest_origins = _mapping(manifest.get("buildOrigins"))
    valid_tags: list[str] = []
    for name in IMAGE_NAMES:
        if manifest_images.get(name) != _mapping(images.get(name)).get("ref"):
            errors.append(f"releaseManifest.images.{name}")
        if manifest_sources.get(name) != source_sha:
            errors.append(f"releaseManifest.imageSources.{name}")
        size = manifest_sizes.get(name)
        if type(size) is not int or size <= 0:
            errors.append(f"releaseManifest.imageSizesBytes.{name}")
        image_ref = _mapping(images.get(name)).get("ref")
        tag = manifest_tags.get(name)
        if not isinstance(image_ref, str) or not IMAGE_RE.fullmatch(image_ref) or not isinstance(tag, str):
            errors.append(f"releaseManifest.tags.{name}")
        else:
            repository = image_ref.split("@", 1)[0]
            tag_repository, separator, tag_name = tag.rpartition(":")
            expected_tag = re.compile(
                rf"^cs-acceptance-{re.escape(str(run_id))}-\d+-\d+-"
                rf"{re.escape(name)}-{re.escape(str(source_sha)[:7])}$"
            )
            if not separator or tag_repository != repository or not expected_tag.fullmatch(tag_name):
                errors.append(f"releaseManifest.tags.{name}")
            else:
                valid_tags.append(tag)
    for name in INFRA_IMAGE_PREFIXES:
        if manifest_infra.get(name) != infra_images.get(name):
            errors.append(f"releaseManifest.infrastructureImages.{name}")
    for name in ("customerOrigin", "customerAdminUrl", "customerCsUrl", "agentWsOrigin"):
        if manifest_origins.get(name) != builds.get(name):
            errors.append(f"releaseManifest.buildOrigins.{name}")
    manifest_hosts = manifest.get("productionHostnames")
    if (
        not isinstance(manifest_hosts, list)
        or any(not isinstance(value, str) for value in manifest_hosts)
        or {value.lower().rstrip(".") for value in manifest_hosts if isinstance(value, str)}
        != set(normalized_production)
    ):
        errors.append("releaseManifest.productionHostnames")
    if len(valid_tags) == len(IMAGE_NAMES) and len(set(valid_tags)) != len(IMAGE_NAMES):
        errors.append("releaseManifest.tags.unique")

    env_values = None
    if isinstance(paths.get("composeEnvFile"), str):
        env_values = _read_env_without_logging(paths["composeEnvFile"])
    if env_values is None:
        errors.append("paths.composeEnvReadable")
    else:
        expected_env = {
            "RUNTIME_ENV_FILE": paths.get("runtimeEnvFile"),
            "CS_ACCEPTANCE_CONTAINER_PREFIX": project_name,
            "CS_ACCEPTANCE_EVAL_RUNS_DIR": paths.get("evalRunsHostDir"),
            "EVAL_RUNS_HOST_DIR": paths.get("evalRunsHostDir"),
            "CS_ACCEPTANCE_CUSTOMER_PORT": str(_mapping(root.get("ports")).get("customer", "")),
            "CS_ACCEPTANCE_ADMIN_PORT": str(_mapping(root.get("ports")).get("admin", "")),
            "CS_ACCEPTANCE_AGENT_PORT": str(_mapping(root.get("ports")).get("agent", "")),
            "CS_ACCEPTANCE_GATEWAY_PORT": str(_mapping(root.get("ports")).get("gateway", "")),
            "CS_ACCEPTANCE_APISIX_IMAGE": infra_images.get("apisix"),
            "CS_ACCEPTANCE_POSTGRES_IMAGE": infra_images.get("postgres"),
            "CS_ACCEPTANCE_REDIS_IMAGE": infra_images.get("redis"),
            "CS_ACCEPTANCE_PGBOUNCER_IMAGE": infra_images.get("pgbouncer"),
        }
        for name in IMAGE_NAMES:
            expected_env[f"IMAGE_{name.upper()}"] = _mapping(images.get(name)).get("ref")
        for key, expected in expected_env.items():
            if not isinstance(expected, str) or not expected or env_values.get(key) != expected:
                errors.append(f"composeEnv.{key}")
        secret_keys = (
            "PGPASSWORD",
            "PG_READONLY_PASSWORD",
            "REDIS_PASSWORD",
            "REDIS_BROKER_PASSWORD",
            "AUTH_REDIS_PASSWORD",
            "API_KEY",
            "JWT_SECRET",
            "GATEWAY_TRUST_SECRET",
        )
        seen_secrets: set[str] = set()
        for key in secret_keys:
            value = env_values.get(key, "")
            lowered = value.lower()
            if (
                not value
                or "<" in value
                or ">" in value
                or lowered.startswith(("replace", "change-me", "changeme", "example"))
            ):
                errors.append(f"composeEnv.{key}")
            elif value in seen_secrets:
                errors.append("composeEnv.uniqueSecrets")
            else:
                seen_secrets.add(value)

    runtime_values = None
    if isinstance(paths.get("runtimeEnvFile"), str):
        runtime_values = _read_env_without_logging(paths["runtimeEnvFile"])
    if runtime_values is None:
        errors.append("paths.runtimeEnvReadable")
    else:
        if runtime_values.get("ENV_MODE") != "cloud":
            errors.append("runtimeEnv.ENV_MODE")
        for key, value in runtime_values.items():
            if key not in RUNTIME_ENV_ALLOWED_KEYS:
                errors.append("runtimeEnv.nonAllowlistedKey")
                break

    overlay_text = ""
    try:
        overlay_text = compose_overlay.read_text(encoding="utf-8")
    except OSError:
        errors.append("composeOverlay.readable")
    if "internal: true" not in overlay_text:
        errors.append("composeOverlay.internalNetwork")
    admin_edge_match = re.search(
        r"(?ms)^  cs-acceptance-admin-edge:\n(?P<body>.*?)(?=^services:\n|\Z)",
        overlay_text,
    )
    if admin_edge_match is None or "internal: true" not in admin_edge_match.group("body"):
        errors.append("composeOverlay.adminEdgeInternal")
    for required in (
        "CS_BUSINESS_GATEWAY_MODE=sandbox",
        "CS_REFUND_REQUEST_MODE=sandbox",
        "CS_INVOICE_MODE=disabled",
        "CS_AUTO_DUPLICATE_REFUND_MODE=disabled",
        "CS_DISPATCH_MODE=enforce",
        "CS_TIMEOUT_TICKET_SUMMARY_ENABLED=false",
        "CS_AGENT_ASSIST_ENABLED=false",
        "CS_CHAT_FALLBACK_ENABLED=false",
        "CS_UNDERSTANDING_LLM_ENABLED=false",
        "CS_SLOT_LLM_ENABLED=false",
        "CS_RESPONSE_COMPOSER_ENABLED=false",
        "CS_COMPLAINT_LLM_ENABLED=false",
        "CS_SUPERVISOR_LLM_ENABLED=false",
        "AI_TOOLS_ENABLED=false",
        "ENABLE_LLM_METADATA_EXTRACT=false",
        "ENABLE_LLM_GUARD=false",
        "OLLAMA_HOST=http://model-disabled.invalid:11434",
    ):
        if required not in overlay_text:
            errors.append(f"composeOverlay.{required.split('=')[0]}")
    if re.search(r"(?m)^\s+external:\s*true\s*$", overlay_text):
        errors.append("composeOverlay.externalResources")
    for name in PORT_RESET_SERVICES:
        service_match = re.search(
            rf"(?ms)^  {re.escape(name)}:\n(?P<body>.*?)(?=^  [a-z0-9_-]+:\n|\Z)",
            overlay_text,
        )
        if service_match is None or "ports: !reset []" not in service_match.group("body"):
            errors.append(f"composeOverlay.resetPorts.{name}")
    for binding in LOOPBACK_BINDINGS:
        if binding not in overlay_text:
            errors.append("composeOverlay.expectedLoopbackBinding")
    admin_body = _compose_service_body(overlay_text, "frontend-admin")
    apisix_body = _compose_service_body(overlay_text, "apisix")
    if admin_body is None:
        errors.append("composeOverlay.adminService")
    else:
        admin_networks = _overridden_networks(admin_body)
        if admin_networks != ["cs-acceptance-admin-edge"]:
            errors.append("composeOverlay.adminGatewayOnly")
        if "127.0.0.1:${CS_ACCEPTANCE_ADMIN_PORT:?required}:3000" not in admin_body:
            errors.append("composeOverlay.adminLoopbackBinding")
        if (
            "API_URL: http://apisix:9080" not in admin_body
            or "API_KEY: ${API_KEY:?API_KEY is required}" not in admin_body
        ):
            errors.append("composeOverlay.adminGatewayTarget")
        if 'limits: { memory: 256m, cpus: "0.5" }' not in admin_body:
            errors.append("composeOverlay.adminCapacity")
    if apisix_body is None:
        errors.append("composeOverlay.apisixService")
    else:
        apisix_networks = _overridden_networks(apisix_body)
        if apisix_networks != ["agent-net", "cs-acceptance-admin-edge"]:
            errors.append("composeOverlay.apisixAdminEdge")

    release_overlay_path = repo_root / "部署" / "prod-4c8g" / "docker-compose.release.yml"
    try:
        release_overlay_text = release_overlay_path.read_text(encoding="utf-8")
    except OSError:
        release_overlay_text = ""
        errors.append("composeRelease.readable")
    release_admin_body = _compose_service_body(release_overlay_text, "frontend-admin")
    if release_admin_body is None or "image: ${IMAGE_ADMIN:?IMAGE_ADMIN is required}" not in release_admin_body:
        errors.append("composeRelease.adminDigestImage")
    app_match = re.search(
        r"(?ms)^  app:\n(?P<body>.*?)(?=^  [a-z0-9_-]+:\n|\Z)",
        overlay_text,
    )
    if app_match is None:
        errors.append("composeOverlay.appDependencyBlock")
    else:
        dependency_parts = app_match.group("body").split("    depends_on: !override\n", maxsplit=1)
        if len(dependency_parts) != 2:
            errors.append("composeOverlay.appDependencyBlock")
        else:
            dependency_block = dependency_parts[1].split("    environment:\n", maxsplit=1)[0]
            if "rag-service:" in dependency_block:
                errors.append("composeOverlay.noRagDependency")
    if re.search(r"(?m)^\s+-\s+(?:0\.0\.0\.0:|\[::\]:|[^\s#]+:\d+:\d+)", overlay_text):
        errors.append("composeOverlay.loopbackPortsOnly")

    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description="离线检查客服隔离验收 profile；不会联系服务器或读取 env 内容。")
    parser.add_argument("--profile", required=True, help="仓库外的不含秘密值 JSON")
    parser.add_argument("--repo", default=".", help="仓库根目录")
    args = parser.parse_args()

    repo_root = Path(args.repo).resolve()
    overlay = repo_root / "部署" / "cs-acceptance" / "docker-compose.acceptance.yml"
    profile_path = Path(args.profile)
    if not _outside_repo_path(str(profile_path), repo_root):
        print("BLOCKED：验收清单必须是仓库外已存在的文件。", file=sys.stderr)
        return 2
    try:
        profile = json.loads(profile_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        print("BLOCKED：验收清单无法读取或不是有效 JSON。", file=sys.stderr)
        return 2

    errors = validate_profile(profile, repo_root, overlay)
    if errors:
        print("BLOCKED：隔离验收前置不完整；需修正字段：" + ", ".join(errors))
        return 2
    print("PASS：离线清单和 Compose 安全条件检查通过；尚未连接或部署任何服务。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
