"""MCP 隔离验收的静态检查、启动门禁和完成门禁。"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import ssl
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import (
    HTTPRedirectHandler,
    HTTPSHandler,
    ProxyHandler,
    build_opener,
)

from local_idp_config import (
    LOCAL_IDP_AUDIENCES,
    LOCAL_IDP_CA_BUNDLE_PATH,
    LOCAL_IDP_INTERNAL_DISCOVERY_URL,
    LOCAL_IDP_INTROSPECTION_URL,
    LOCAL_IDP_ISSUER_URL,
    LOCAL_IDP_PUBLIC_BASE_URL,
    LOCAL_IDP_PUBLIC_INTROSPECTION_URL,
    LOCAL_IDP_USERS_FILE,
    LOCAL_INTROSPECTION_CLIENT_ID,
    LOCAL_MCP_RESOURCE_URL,
    LOCAL_TENANT_ID,
    validate_local_apisix,
    validate_local_idp_urls,
    validate_local_realm,
    validate_local_tls_artifacts,
    validate_local_user_import,
)

try:
    ROOT = Path(__file__).resolve().parents[4]
except IndexError:
    ROOT = Path("/")
ACCEPTANCE_DIR = Path(__file__).resolve().parent
COMPOSE_FILE = ACCEPTANCE_DIR / "compose.yaml"
PROBE_COMPOSE_FILE = ACCEPTANCE_DIR / "egress-probe-compose.yaml"
READINESS_FILE = ACCEPTANCE_DIR / "readiness.json"
ALLOWLIST_FILE = ACCEPTANCE_DIR / "idp-allowlist.txt"
PROBE_RESULT_FILE = ACCEPTANCE_DIR / "egress-probe-result.json"
LOCAL_REALM_FILE = ACCEPTANCE_DIR / "mcp-acceptance-realm.json"
LOCAL_APISIX_BASE_FILE = ACCEPTANCE_DIR / "apisix.base.yaml"
LOCAL_APISIX_RENDERED_FILE = (
    ACCEPTANCE_DIR / "runtime" / "apisix.local.yaml"
)


PROJECT_NAME = "agent-mcp-acceptance"
PROBE_PROJECT_NAME = "agent-mcp-egress-probe"
_HOST_PATTERN = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?"
    r"(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)*$"
)


class _NoRedirectHandler(HTTPRedirectHandler):
    """TLS discovery 不跟随重定向到其它地址。"""

    def redirect_request(self, request, response, code, message, headers, new_url):
        return None
FINGERPRINT_FILES = (
    "compose.yaml",
    "compose.local-idp.yaml",
    "egress-probe-compose.yaml",
    "preflight.py",
    "egress_probe.py",
    "local_idp_config.py",
    "test_preflight.py",
    "squid.conf",
    "idp-allowlist.txt",
    "seed-documents.sql",
    "keycloak/mcp-acceptance-realm.json",
    "keycloak/mcp-acceptance-users-0.json",
    "local-idp-check.vars",
)
SNAPSHOT_PATHS = (
    "backend",
    "mcp_servers",
    "scripts",
    "frontend-admin",
    "apisix",
    "Dockerfile",
    "pyproject.toml",
    "constraints",
    "requirements-lock.txt",
    "requirements-lock-runtime.txt",
    "docs/customer-service/kb",
    "docs/customer-service/demo-kb",
)
PRE_PROBE_EVIDENCE = (
    "approved_idp_and_client",
    "platform_admin_test_identity",
    "mcp_positive_test_identity",
    "mcp_missing_scope_identity",
    "mcp_other_tenant_identity",
    "idp_egress_allowlist_reviewed",
)
COMPLETION_EVIDENCE = (
    "model_vendor_egress_blocked",
    "trace_persisted_and_read_back",
    "admin_trace_same_id",
)
LOCAL_COMPLETION_EVIDENCE = (
    "authorization_code_pkce_completed",
    "mcp_oauth_introspection_validated",
    "gateway_mcp_read_completed",
    "trace_persisted_and_read_back",
    "admin_trace_same_id",
)


def _git(*args: str) -> bytes:
    result = subprocess.run(
        ["git", *args], cwd=ROOT, check=True, capture_output=True,
    )
    return result.stdout


def candidate_fingerprint() -> tuple[str, str]:
    """覆盖候选代码、未跟踪源码与验收配置，不读环境文件。"""
    head = _git("rev-parse", "HEAD").decode("ascii").strip()
    patch = _git("diff", "--binary", "HEAD", "--", *SNAPSHOT_PATHS)
    digest = hashlib.sha256()
    digest.update(b"mcp-admin-acceptance-source-v1\0")
    digest.update(head.encode("ascii"))
    digest.update(b"\0")
    digest.update(patch)

    untracked = _git(
        "ls-files", "--others", "--exclude-standard", "-z", "--",
        *SNAPSHOT_PATHS,
    ).decode("utf-8").split("\0")
    for relative in sorted(path for path in untracked if path):
        path = ROOT / relative
        if not path.is_file():
            continue
        content = path.read_bytes()
        digest.update(b"untracked\0")
        digest.update(relative.replace("\\", "/").encode("utf-8"))
        digest.update(b"\0")
        digest.update(len(content).to_bytes(8, "big"))
        digest.update(content)

    for relative in FINGERPRINT_FILES:
        path = ACCEPTANCE_DIR / relative
        if not path.is_file():
            raise FileNotFoundError(f"验收配置缺文件：{relative}")
        content = path.read_bytes()
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(len(content).to_bytes(8, "big"))
        digest.update(content)
    return head, digest.hexdigest()


def _readiness() -> dict:
    return json.loads(READINESS_FILE.read_text(encoding="utf-8"))


def _allowed_hosts() -> set[str]:
    hosts: set[str] = set()
    for raw in ALLOWLIST_FILE.read_text(encoding="utf-8").splitlines():
        host = raw.strip().lower()
        if not host or host.startswith("#"):
            continue
        if not _HOST_PATTERN.fullmatch(host):
            raise ValueError("IdP 出站白名单只能写精确 DNS 主机名")
        hosts.add(host)
    if not hosts:
        raise ValueError("IdP 出站白名单为空，验收网关必须拒绝启动")
    return hosts


def _host_from_url(name: str) -> str:
    raw = os.getenv(name, "").strip()
    parsed = urlsplit(raw)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError(f"{name} 必须是有效 HTTPS 地址")
    return parsed.hostname.lower()


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def evaluate_probe_gate(
    state: dict,
    fingerprint: str,
    allowed_hosts: set[str],
    issuer_host: str,
    introspection_host: str,
) -> list[str]:
    """检查是否允许仅启动 IdP 出站探针，不要求运行后 Trace 证据。"""
    blockers: list[str] = []
    if state.get("schema_version") != 2:
        blockers.append("readiness.json 不是双阶段门禁格式")
    if state.get("source_sha256") != fingerprint:
        blockers.append("readiness.json 与当前候选源码指纹不一致")
    if not allowed_hosts:
        blockers.append("IdP 出站白名单为空")
    if set(state.get("approved_idp_hosts") or []) != allowed_hosts:
        blockers.append("已批准 IdP 主机与代理白名单不一致")
    if issuer_host not in allowed_hosts or introspection_host not in allowed_hosts:
        blockers.append("IdP issuer/introspection 主机未同时列入出口白名单")

    evidence = state.get("prestart", {}).get("evidence", {})
    blockers.extend(
        f"启动前证据未确认：{key}"
        for key in PRE_PROBE_EVIDENCE
        if evidence.get(key) is not True
    )
    return blockers


def _probe_report_blockers(
    state: dict,
    fingerprint: str,
    allowed_hosts: set[str],
    report_path: Path,
) -> list[str]:
    blockers: list[str] = []
    probe_evidence = state.get("prestart", {}).get("egress_probe", {})
    if probe_evidence.get("passed") is not True:
        blockers.append("受限 IdP 出站探针尚未通过人工核对")
    if probe_evidence.get("source_sha256") != fingerprint:
        blockers.append("出站探针证据不属于当前候选源码指纹")
    if not report_path.is_file():
        blockers.append("找不到受限出站探针报告")
        return blockers

    try:
        report_bytes = report_path.read_bytes()
        report = json.loads(report_bytes.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        blockers.append("受限出站探针报告不可读取")
        return blockers

    expected_hash = probe_evidence.get("result_sha256")
    if not expected_hash or hashlib.sha256(report_bytes).hexdigest() != expected_hash:
        blockers.append("出站探针报告哈希与人工核对记录不一致")
    if report.get("source_sha256") != fingerprint:
        blockers.append("出站探针报告不属于当前候选源码指纹")
    if report.get("passed") is not True:
        blockers.append("受限出站探针未报告通过")

    checks = report.get("checks", {})
    allowed_results = checks.get("approved_idp_connect", {})
    if set(allowed_results) != allowed_hosts or any(
        allowed_results.get(host) != 200 for host in allowed_hosts
    ):
        blockers.append("IdP HTTPS CONNECT 探针结果不完整或未连通")
    if checks.get("unlisted_https_connect") != 403:
        blockers.append("未列入白名单的 HTTPS 目标未被探针确认拒绝")
    if checks.get("plain_http_connect") != 403:
        blockers.append("普通 HTTP 目标未被探针确认拒绝")
    return blockers


def evaluate_startup_gate(
    state: dict,
    fingerprint: str,
    allowed_hosts: set[str],
    issuer_host: str,
    introspection_host: str,
    report_path: Path,
) -> list[str]:
    """检查 API/MCP 启动前条件；不读取最终验收证据。"""
    blockers = evaluate_probe_gate(
        state, fingerprint, allowed_hosts, issuer_host, introspection_host,
    )
    blockers.extend(
        _probe_report_blockers(state, fingerprint, allowed_hosts, report_path)
    )
    return blockers


def evaluate_completion_gate(
    state: dict,
    fingerprint: str,
    allowed_hosts: set[str],
    issuer_host: str,
    introspection_host: str,
    report_path: Path,
) -> list[str]:
    """检查真实验收是否完成，Trace 与最终出口证据只在此门禁判定。"""
    blockers = evaluate_startup_gate(
        state, fingerprint, allowed_hosts, issuer_host, introspection_host,
        report_path,
    )
    acceptance = state.get("acceptance", {})
    if acceptance.get("complete") is not True:
        blockers.append("真实隔离验收尚未标记完成")
    if acceptance.get("source_sha256") != fingerprint:
        blockers.append("验收完成证据不属于当前候选源码指纹")
    evidence = acceptance.get("evidence", {})
    blockers.extend(
        f"验收完成证据未确认：{key}"
        for key in COMPLETION_EVIDENCE
        if evidence.get(key) is not True
    )
    return blockers


def evaluate_local_profile_gate(
    state: dict,
    fingerprint: str,
    issuer_url: str,
    realm: dict,
    base_apisix: str,
    rendered_apisix: str,
    introspection_url: str = LOCAL_IDP_INTROSPECTION_URL,
    resource_url: str = LOCAL_MCP_RESOURCE_URL,
    audience: str = LOCAL_IDP_AUDIENCES,
    client_id: str = LOCAL_INTROSPECTION_CLIENT_ID,
    discovery_url: str = LOCAL_IDP_INTERNAL_DISCOVERY_URL,
) -> list[str]:
    """检查本机 IdP 静态契约；不读取账号、密钥或运行证据。"""
    blockers: list[str] = []
    if state.get("schema_version") != 2:
        blockers.append("readiness.json 不是双阶段门禁格式")
    if state.get("source_sha256") != fingerprint:
        blockers.append("readiness.json 与当前候选源码指纹不一致")

    local = state.get("local_idp", {})
    if local.get("enabled") is not True:
        blockers.append("本机合成 IdP 验收没有显式启用")
    if local.get("source_sha256") != fingerprint:
        blockers.append("本机 IdP 配置不属于当前候选源码指纹")
    if local.get("issuer_url") != LOCAL_IDP_ISSUER_URL:
        blockers.append("readiness 中的本机 IdP issuer 与固定隔离地址不一致")
    if local.get("tenant_id") != LOCAL_TENANT_ID:
        blockers.append("本机验收租户不是专用合成租户")
    if issuer_url != LOCAL_IDP_ISSUER_URL:
        blockers.append("浏览器 IdP issuer 必须使用固定的本机 HTTPS 回环地址")
    if introspection_url != LOCAL_IDP_INTROSPECTION_URL:
        blockers.append("MCP introspection 只能使用隔离网络内的 Keycloak 地址")
    if resource_url != LOCAL_MCP_RESOURCE_URL:
        blockers.append("本机 MCP 资源地址只能使用隔离知识域 MCP 地址")
    if audience != LOCAL_IDP_AUDIENCES:
        blockers.append("本机 MCP audience 必须与隔离 IdP 客户端和资源地址一致")
    if client_id != LOCAL_INTROSPECTION_CLIENT_ID:
        blockers.append("本机 introspection 客户端必须使用专用隔离客户端")
    blockers.extend(
        validate_local_idp_urls(
            issuer_url, introspection_url, discovery_url,
        )
    )

    blockers.extend(validate_local_realm(realm))
    blockers.extend(validate_local_apisix(base_apisix, rendered_apisix))
    return list(dict.fromkeys(blockers))


def evaluate_local_idp_ready_gate(
    state: dict,
    fingerprint: str,
    issuer_url: str,
    discovery_url: str,
    metadata: dict,
) -> list[str]:
    """验证 discovery 用内网访问，但发现信息仍公布唯一回环 issuer。"""
    blockers: list[str] = []
    local = state.get("local_idp", {})
    if state.get("source_sha256") != fingerprint:
        blockers.append("readiness.json 与当前候选源码指纹不一致")
    if local.get("source_sha256") != fingerprint:
        blockers.append("本机 IdP 运行配置不属于当前候选源码指纹")
    if issuer_url != LOCAL_IDP_ISSUER_URL:
        blockers.append("浏览器 IdP issuer 必须使用固定的本机 HTTPS 回环地址")
    if discovery_url != LOCAL_IDP_INTERNAL_DISCOVERY_URL:
        blockers.append("IdP discovery 只能通过隔离网络内的服务地址读取")
    blockers.extend(
        validate_local_idp_urls(
            issuer_url, LOCAL_IDP_INTROSPECTION_URL, discovery_url,
        )
    )
    if not isinstance(metadata, dict):
        blockers.append("本机 IdP 没有返回有效 OIDC discovery 文档")
        return blockers

    expected_endpoints = {
        "issuer": LOCAL_IDP_ISSUER_URL,
        "authorization_endpoint": (
            LOCAL_IDP_ISSUER_URL + "/protocol/openid-connect/auth"
        ),
        "token_endpoint": (
            LOCAL_IDP_ISSUER_URL + "/protocol/openid-connect/token"
        ),
        "introspection_endpoint": LOCAL_IDP_PUBLIC_INTROSPECTION_URL,
    }
    for field, expected in expected_endpoints.items():
        if metadata.get(field) != expected:
            blockers.append(f"本机 IdP discovery 的 {field} 不匹配")
    response_types = metadata.get("response_types_supported") or []
    if (
        not isinstance(response_types, list)
        or "code" not in response_types
    ):
        blockers.append("本机 IdP discovery 未声明授权码流程")
    return blockers


def evaluate_local_completion_gate(
    state: dict,
    fingerprint: str,
) -> list[str]:
    """单独验收本机真实 Trace，不替代线上 OAuth/检索完成证据。"""
    blockers: list[str] = []
    local = state.get("local_idp", {})
    if local.get("enabled") is not True:
        blockers.append("本机合成 IdP 验收没有显式启用")
    if local.get("source_sha256") != fingerprint:
        blockers.append("本机 IdP 配置不属于当前候选源码指纹")
    acceptance = local.get("runtime_acceptance", {})
    if acceptance.get("complete") is not True:
        blockers.append("本机真实网关与 Trace 验收尚未标记完成")
    if acceptance.get("source_sha256") != fingerprint:
        blockers.append("本机运行证据不属于当前候选源码指纹")
    evidence = acceptance.get("evidence", {})
    blockers.extend(
        f"本机验收证据未确认：{key}"
        for key in LOCAL_COMPLETION_EVIDENCE
        if evidence.get(key) is not True
    )
    return blockers


def static_check() -> tuple[bool, list[str], str, str]:
    """只检查配置结构和指纹，不接 Docker、网络或凭据。"""
    blockers: list[str] = []
    compose = COMPOSE_FILE.read_text(encoding="utf-8")
    local_compose = (ACCEPTANCE_DIR / "compose.local-idp.yaml").read_text(
        encoding="utf-8",
    )
    local_vars = (ACCEPTANCE_DIR / "local-idp-check.vars").read_text(
        encoding="utf-8",
    )
    probe_compose = PROBE_COMPOSE_FILE.read_text(encoding="utf-8")
    squid = (ACCEPTANCE_DIR / "squid.conf").read_text(encoding="utf-8")
    state = _readiness()
    head, fingerprint = candidate_fingerprint()
    try:
        local_realm = json.loads(
            (ACCEPTANCE_DIR / "keycloak" / "mcp-acceptance-realm.json")
            .read_text(encoding="utf-8")
        )
        local_users = json.loads(
            LOCAL_IDP_USERS_FILE.read_text(encoding="utf-8")
        )
        blockers.extend(validate_local_user_import(local_users))
        base_apisix = (ROOT / "apisix" / "apisix.yaml").read_text(
            encoding="utf-8",
        )
        if not LOCAL_APISIX_RENDERED_FILE.is_file():
            blockers.append("尚未生成本机 APISIX 隔离配置")
            rendered_apisix = ""
        else:
            rendered_apisix = LOCAL_APISIX_RENDERED_FILE.read_text(
                encoding="utf-8",
            )
        blockers.extend(evaluate_local_profile_gate(
            state,
            fingerprint,
            LOCAL_IDP_ISSUER_URL,
            local_realm,
            base_apisix,
            rendered_apisix,
        ))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        blockers.append(f"本机 IdP 静态配置无法核对：{type(exc).__name__}")

    for content in (compose, probe_compose, local_compose):
        if "env_file:" in content or ".env" in content:
            blockers.append("Compose 不得引用 .env 或 env_file")
        if "container_name:" in content or "external: true" in content:
            blockers.append("Compose 不得复用固定容器名或外部共享资源")
    if "internal: true" not in compose or "network_mode: none" not in compose:
        blockers.append("验收 Compose 缺少内网或无网络门禁")
    if "internal: true" not in probe_compose or "network_mode: none" not in probe_compose:
        blockers.append("出站探针 Compose 缺少内网或无网络门禁")
    if (
        "acceptance_egress:\n    internal: true" not in local_compose
        or "127.0.0.1:18543:18543" not in local_compose
        or "quay.io/keycloak/keycloak:26.8.2" not in local_compose
    ):
        blockers.append("本机 IdP profile 未固定镜像、回环端口或无外联网络")
    if "platform: linux/amd64" not in local_compose:
        blockers.append("本机 Keycloak 镜像平台必须明确固定为 linux/amd64")
    if "mem_limit: 1536m" not in local_compose or "cpus: 1.0" not in local_compose:
        blockers.append("本机 Keycloak 缺少 1.5 GiB 内存和 1 CPU 限额")
    required_volume_initializer = (
        "keycloak-data-init:",
        'user: "1000:0"',
        "network_mode: none",
        "cap_drop: [ALL]",
        "keycloak_data:/keycloak-data",
        "condition: service_completed_successfully",
    )
    if any(item not in local_compose for item in required_volume_initializer):
        blockers.append("Keycloak 数据卷缺少无网络、仅改属主的最小初始化门禁")
    required_loopback_network = (
        "loopback_ingress:",
        'com.docker.network.bridge.inhibit_ipv4: "true"',
        'com.docker.network.bridge.enable_ip_masquerade: "false"',
        'com.docker.network.bridge.enable_icc: "false"',
        '127.0.0.1:18543:18543',
        "networks:\n      loopback_ingress: {}\n      acceptance_private: {}",
    )
    if any(item not in local_compose for item in required_loopback_network):
        blockers.append("本机 IdP 回环入口网络缺少无网关、无 NAT 的结构性出站限制")
    local_runtime_values = {
        "MCP_ACCEPTANCE_IDP_ISSUER_URL": LOCAL_IDP_ISSUER_URL,
        "MCP_ACCEPTANCE_IDP_INTROSPECTION_URL": LOCAL_IDP_INTROSPECTION_URL,
        "MCP_ACCEPTANCE_IDP_DISCOVERY_URL": LOCAL_IDP_INTERNAL_DISCOVERY_URL,
        "MCP_ACCEPTANCE_MCP_RESOURCE_URL": LOCAL_MCP_RESOURCE_URL,
        "MCP_ACCEPTANCE_IDP_CLIENT_ID": LOCAL_INTROSPECTION_CLIENT_ID,
        "MCP_ACCEPTANCE_IDP_AUDIENCE": LOCAL_IDP_AUDIENCES,
        "MCP_ACCEPTANCE_IDP_TEST_PASSWORD": "TEST_STATIC_CHECK_ONLY_NOT_A_CREDENTIAL",
    }
    configured_values = {
        line.partition("=")[0]: line.partition("=")[2]
        for line in local_vars.splitlines()
        if "=" in line and not line.lstrip().startswith("#")
    }
    if any(configured_values.get(key) != value
           for key, value in local_runtime_values.items()):
        blockers.append("本机静态变量文件包含外部或不匹配的 OAuth 目标")
    required_preflight_mappings = (
        "MCP_ACCEPTANCE_LOCAL_IDP_ISSUER_URL:",
        "MCP_ACCEPTANCE_LOCAL_IDP_INTROSPECTION_URL:",
        "MCP_ACCEPTANCE_LOCAL_IDP_DISCOVERY_URL:",
        "MCP_ACCEPTANCE_LOCAL_MCP_RESOURCE_URL:",
        "MCP_ACCEPTANCE_LOCAL_IDP_AUDIENCE:",
        "MCP_ACCEPTANCE_LOCAL_IDP_CLIENT_ID:",
        "MCP_ACCEPTANCE_IDP_TEST_PASSWORD:",
    )
    if any(mapping not in local_compose for mapping in required_preflight_mappings):
        blockers.append("启动门禁没有接收并核对全部实际 MCP OAuth 目标")
    if (
        "MCP_OAUTH_INTROSPECTION_URL: ${MCP_ACCEPTANCE_IDP_INTROSPECTION_URL:" not in local_compose
        or "MCP_OAUTH_RESOURCE_URL: ${MCP_ACCEPTANCE_MCP_RESOURCE_URL:" not in local_compose
        or "MCP_OAUTH_AUDIENCES: ${MCP_ACCEPTANCE_IDP_AUDIENCE:" not in local_compose
        or "MCP_OAUTH_CLIENT_ID: ${MCP_ACCEPTANCE_IDP_CLIENT_ID:" not in local_compose
        or f"MCP_OAUTH_CA_BUNDLE: {LOCAL_IDP_CA_BUNDLE_PATH}" not in local_compose
    ):
        blockers.append("MCP 服务的 OAuth 目标没有绑定到已核验的隔离配置")
    required_tls_settings = (
        "--https-port=18543",
        'KC_HTTP_ENABLED: "false"',
        'KC_HTTPS_PORT: "18543"',
        "KC_HTTPS_CERTIFICATE_FILE: /opt/keycloak/conf/tls/server.crt",
        "KC_HTTPS_CERTIFICATE_KEY_FILE: /opt/keycloak/conf/tls/server.key",
        f"KC_HOSTNAME: {LOCAL_IDP_PUBLIC_BASE_URL}",
        'KC_HOSTNAME_STRICT: "true"',
        "/acceptance/tls/ca.pem:ro",
        "/opt/keycloak/conf/tls:ro",
        "127.0.0.1:18543:18543",
        "mcp-acceptance-users-0.json:/opt/keycloak/data/import/mcp-acceptance-users-0.json:ro",
        "MCP_ACCEPTANCE_IDP_TEST_PASSWORD: ${MCP_ACCEPTANCE_IDP_TEST_PASSWORD:",
        "MCP_ACCEPTANCE_LOCAL_IDP_CA_BUNDLE: /acceptance/tls/ca.pem",
        "MCP_ALLOWED_ORIGINS: http://127.0.0.1:19080,http://127.0.0.1:6274",
    )
    if any(setting not in local_compose for setting in required_tls_settings):
        blockers.append("本机 Keycloak 未启用严格 HTTPS、正确 SAN 路径或只读专用 CA")
    if "mcp-idp.localhost" in local_compose:
        blockers.append("Compose 不得使用未验证的 mcp-idp.localhost 名称")
    if "http://localhost:6274" in local_compose:
        blockers.append("本机 OAuth 客户端不得混用 localhost 与 127.0.0.1")
    if "http_access allow CONNECT approved_idp" not in squid:
        blockers.append("出口代理未限制为 IdP HTTPS CONNECT 白名单")
    if "http_access deny all" not in squid:
        blockers.append("出口代理缺少默认拒绝规则")
    policy_order = (
        "http_access deny !TLS_port",
        "http_access deny CONNECT !TLS_port",
        "http_access allow CONNECT approved_idp",
        "http_access deny all",
    )
    positions = [squid.find(rule) for rule in policy_order]
    if any(position < 0 for position in positions) or positions != sorted(positions):
        blockers.append("出口代理规则未按精确白名单后默认拒绝的顺序配置")
    if f"name: {PROJECT_NAME}" not in compose:
        blockers.append("验收 Compose 项目名不固定，无法证明命名卷隔离")
    if not all(
        f"  {volume}:" in compose
        for volume in ("postgres_data", "cache_redis_data", "auth_redis_data")
    ):
        blockers.append("PostgreSQL/Redis 未配置项目专属命名卷")
    if f"name: {PROBE_PROJECT_NAME}" not in probe_compose:
        blockers.append("探针 Compose 项目名未与应用验收栈隔离")
    if 'MAIN_LLM_WARMUP_ENABLED: "false"' not in compose:
        blockers.append("API 没有显式关闭启动模型预热")
    if "aliases: [app]" not in compose:
        blockers.append("APISIX 的 app:8000 上游未指向本隔离 API")
    for binding in (
        '"127.0.0.1:19080:3000"',
        '"127.0.0.1:19090:9080"',
    ):
        if binding not in compose:
            blockers.append(f"缺少仅回环绑定：{binding}")
    compose_lines = compose.splitlines()
    for service in (
        "postgres", "cache-redis", "auth-redis", "egress-proxy",
        "db-migrate", "seed-synthetic-data", "api", "mcp-knowledge",
        "apisix", "frontend-admin",
    ):
        line_index = next(
            (index for index, line in enumerate(compose_lines)
             if line == f"  {service}:"),
            None,
        )
        if line_index is None:
            blockers.append(f"验收 Compose 缺少服务：{service}")
            continue
        end_index = next(
            (index for index in range(line_index + 1, len(compose_lines))
             if compose_lines[index].strip()
             and len(compose_lines[index]) - len(compose_lines[index].lstrip()) == 2),
            len(compose_lines),
        )
        service_block = "\n".join(compose_lines[line_index:end_index])
        if "condition: service_completed_successfully" not in service_block:
            blockers.append(f"{service} 未依赖启动前门禁")
    if '"--container-gate", "app"' not in compose:
        blockers.append("API/MCP Compose 缺少应用启动门禁")
    if '"--container-gate", "probe"' not in probe_compose:
        blockers.append("受限探针 Compose 缺少启动前门禁")
    if "networks: [probe_private]" not in probe_compose:
        blockers.append("出站探针没有限制在隔离私网")
    if "networks: [acceptance_private]" not in compose:
        blockers.append("应用服务未明确加入验收内网")
    if state.get("schema_version") != 2:
        blockers.append("readiness.json 未使用双阶段门禁格式")
    if state.get("source_sha256") != fingerprint:
        blockers.append("readiness.json 的源码指纹与当前候选不一致")

    pre_evidence = state.get("prestart", {}).get("evidence", {})
    missing_pre = [
        key for key in PRE_PROBE_EVIDENCE if pre_evidence.get(key) is not True
    ]
    completion = state.get("acceptance", {})
    completion_evidence = completion.get("evidence", {})
    missing_completion = [
        key for key in COMPLETION_EVIDENCE
        if completion_evidence.get(key) is not True
    ]
    local_acceptance = state.get("local_idp", {}).get(
        "runtime_acceptance", {},
    )
    missing_local_completion = [
        key for key in LOCAL_COMPLETION_EVIDENCE
        if local_acceptance.get("evidence", {}).get(key) is not True
    ]
    notes = []
    if missing_pre:
        notes.append("缺少探针前证据：" + ", ".join(missing_pre))
    if state.get("prestart", {}).get("egress_probe", {}).get("passed") is not True:
        notes.append("受限 IdP 出站探针未通过")
    if missing_completion:
        notes.append("缺少验收完成证据：" + ", ".join(missing_completion))
    if missing_local_completion:
        notes.append(
            "本机真实 Trace 验收未完成：" + ", ".join(missing_local_completion)
        )
    detail = fingerprint
    if notes:
        detail += "; " + "；".join(notes)
    return not blockers, blockers, head, detail


def container_gate(stage: str) -> int:
    """容器内门禁；不输出密钥或身份令牌。"""
    if stage == "local-idp-config":
        try:
            state = _readiness()
            realm = json.loads(
                (ACCEPTANCE_DIR / "mcp-acceptance-realm.json")
                .read_text(encoding="utf-8")
            )
            user_import = json.loads(
                (ACCEPTANCE_DIR / "mcp-acceptance-users-0.json")
                .read_text(encoding="utf-8")
            )
            base_apisix = (ACCEPTANCE_DIR / "apisix.base.yaml").read_text(
                encoding="utf-8",
            )
            rendered_apisix = (ACCEPTANCE_DIR / "apisix.local.yaml").read_text(
                encoding="utf-8",
            )
            blockers = evaluate_local_profile_gate(
                state,
                os.getenv("MCP_ACCEPTANCE_SOURCE_SHA256", "").strip(),
                os.getenv("MCP_ACCEPTANCE_LOCAL_IDP_ISSUER_URL", "").strip(),
                realm,
                base_apisix,
                rendered_apisix,
                os.getenv(
                    "MCP_ACCEPTANCE_LOCAL_IDP_INTROSPECTION_URL", "",
                ).strip(),
                os.getenv("MCP_ACCEPTANCE_LOCAL_MCP_RESOURCE_URL", "").strip(),
                os.getenv("MCP_ACCEPTANCE_LOCAL_IDP_AUDIENCE", "").strip(),
                os.getenv("MCP_ACCEPTANCE_LOCAL_IDP_CLIENT_ID", "").strip(),
                os.getenv(
                    "MCP_ACCEPTANCE_LOCAL_IDP_DISCOVERY_URL", "",
                ).strip(),
            )
            blockers.extend(validate_local_user_import(user_import))
            blockers.extend(
                validate_local_tls_artifacts(Path("/acceptance/tls"))
            )
        except Exception as exc:
            print(f"隔离门禁拒绝：{type(exc).__name__}", file=sys.stderr)
            return 2
        if blockers:
            print("隔离门禁拒绝（local-idp-config）：")
            for blocker in dict.fromkeys(blockers):
                print(f"- {blocker}")
            return 2
        print("隔离门禁通过（local-idp-config）；未读取或显示任何凭据。")
        return 0

    if stage == "local-idp-ready":
        try:
            state = _readiness()
            fingerprint = os.getenv(
                "MCP_ACCEPTANCE_SOURCE_SHA256", "",
            ).strip()
            issuer = os.getenv(
                "MCP_ACCEPTANCE_LOCAL_IDP_ISSUER_URL", "",
            ).strip()
            discovery_url = os.getenv(
                "MCP_ACCEPTANCE_LOCAL_IDP_DISCOVERY_URL", "",
            ).strip()
            ca_bundle = os.getenv(
                "MCP_ACCEPTANCE_LOCAL_IDP_CA_BUNDLE", "",
            ).strip()
            if ca_bundle != LOCAL_IDP_CA_BUNDLE_PATH:
                raise RuntimeError("本机 IdP 必须使用专用只读 CA 文件")
            expected_metadata = {
                "issuer": LOCAL_IDP_ISSUER_URL,
                "authorization_endpoint": (
                    LOCAL_IDP_ISSUER_URL
                    + "/protocol/openid-connect/auth"
                ),
                "token_endpoint": (
                    LOCAL_IDP_ISSUER_URL
                    + "/protocol/openid-connect/token"
                ),
                "introspection_endpoint": LOCAL_IDP_PUBLIC_INTROSPECTION_URL,
                "response_types_supported": ["code"],
            }
            blockers = evaluate_local_idp_ready_gate(
                state, fingerprint, issuer, discovery_url, expected_metadata,
            )
        except Exception as exc:
            print(f"隔离门禁拒绝：{type(exc).__name__}", file=sys.stderr)
            return 2
        if blockers:
            print("隔离门禁拒绝（local-idp-ready）：")
            for blocker in dict.fromkeys(blockers):
                print(f"- {blocker}")
            return 2

        try:
            tls_context = ssl.create_default_context(cafile=ca_bundle)
        except (OSError, ssl.SSLError, ValueError):
            print("隔离门禁拒绝：本机 IdP 专用 CA 文件无效")
            return 2
        opener = build_opener(
            ProxyHandler({}),
            HTTPSHandler(context=tls_context),
            _NoRedirectHandler(),
        )
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            try:
                with opener.open(discovery_url, timeout=2) as response:
                    if response.geturl() != discovery_url:
                        print("隔离门禁拒绝：本机 IdP discovery 发生重定向")
                        return 2
                    metadata = json.loads(response.read().decode("utf-8"))
                blockers = evaluate_local_idp_ready_gate(
                    state, fingerprint, issuer, discovery_url, metadata,
                )
                if blockers:
                    print("隔离门禁拒绝（local-idp-ready）：")
                    for blocker in dict.fromkeys(blockers):
                        print(f"- {blocker}")
                    return 2
                print(
                    "隔离门禁通过（local-idp-ready）；"
                    "OIDC discovery 只指向本机 IdP。",
                )
                return 0
            except HTTPError:
                print("隔离门禁拒绝：本机 IdP discovery 不允许重定向或错误状态")
                return 2
            except Exception:
                time.sleep(1)

        print("隔离门禁拒绝：本机 IdP 未在 90 秒内提供 OIDC discovery")
        return 2

    try:
        state = _readiness()
        allowed = _allowed_hosts()
        issuer_host = _host_from_url("MCP_ACCEPTANCE_IDP_ISSUER_URL")
        introspection_host = _host_from_url("MCP_ACCEPTANCE_IDP_INTROSPECTION_URL")
    except Exception as exc:
        print(f"隔离门禁拒绝：{type(exc).__name__}", file=sys.stderr)
        return 2

    fingerprint = os.getenv("MCP_ACCEPTANCE_SOURCE_SHA256", "").strip()
    if stage == "probe":
        blockers = evaluate_probe_gate(
            state, fingerprint, allowed, issuer_host, introspection_host,
        )
    elif stage == "app":
        blockers = evaluate_startup_gate(
            state, fingerprint, allowed, issuer_host, introspection_host,
            PROBE_RESULT_FILE,
        )
    else:
        blockers = ["未知门禁阶段"]

    if blockers:
        print(f"隔离门禁拒绝（{stage}）：")
        for blocker in dict.fromkeys(blockers):
            print(f"- {blocker}")
        return 2
    print(f"隔离门禁通过（{stage}）；未读取或显示任何凭据。")
    return 0


def startup_check() -> int:
    """在本机只读检查 API/MCP 是否满足启动前条件。"""
    ok, blockers, _head, _detail = static_check()
    if not ok:
        blockers = list(blockers)
    else:
        try:
            issuer_host = _host_from_url("MCP_ACCEPTANCE_IDP_ISSUER_URL")
            introspection_host = _host_from_url(
                "MCP_ACCEPTANCE_IDP_INTROSPECTION_URL"
            )
            _head, fingerprint = candidate_fingerprint()
            blockers = evaluate_startup_gate(
                _readiness(), fingerprint, _allowed_hosts(), issuer_host,
                introspection_host, PROBE_RESULT_FILE,
            )
        except Exception as exc:
            blockers = [f"启动前检查无法完成：{type(exc).__name__}"]
    if blockers:
        print("API/MCP 启动前检查未通过：")
        for blocker in dict.fromkeys(blockers):
            print(f"- {blocker}")
        return 2
    print("API/MCP 启动前条件通过；仍未代表真实验收完成。")
    return 0


def completion_check() -> int:
    """只检查验收完成证据，不生成或修改任何证据。"""
    ok, blockers, _head, _detail = static_check()
    if ok:
        try:
            issuer_host = _host_from_url("MCP_ACCEPTANCE_IDP_ISSUER_URL")
            introspection_host = _host_from_url(
                "MCP_ACCEPTANCE_IDP_INTROSPECTION_URL"
            )
            _head, fingerprint = candidate_fingerprint()
            blockers = evaluate_completion_gate(
                _readiness(), fingerprint, _allowed_hosts(), issuer_host,
                introspection_host, PROBE_RESULT_FILE,
            )
        except Exception as exc:
            blockers = [f"验收完成检查无法完成：{type(exc).__name__}"]
    if blockers:
        print("真实验收完成检查未通过：")
        for blocker in dict.fromkeys(blockers):
            print(f"- {blocker}")
        return 2
    print("真实隔离验收完成证据齐全。")
    return 0


def local_profile_check() -> int:
    """只读核对本机合成 IdP 配置和隔离 APISIX 输出。"""
    ok, blockers, head, detail = static_check()
    if not ok:
        print("本机合成 IdP profile 静态检查未通过：")
        for blocker in blockers:
            print(f"- {blocker}")
        return 2
    source_sha, *_notes = detail.split(";", 1)
    print(
        "本机合成 IdP profile 静态检查通过；"
        f"基线 HEAD={head}；候选源码 SHA-256={source_sha}"
    )
    print("未启动容器、未连接 IdP、未读取凭据；真实 Trace 尚未验收。")
    return 0


def local_completion_check() -> int:
    """只核对本机真实网关/Trace 证据，不替代生产验收。"""
    ok, blockers, _head, _detail = static_check()
    if ok:
        try:
            _head, fingerprint = candidate_fingerprint()
            blockers = evaluate_local_completion_gate(
                _readiness(), fingerprint,
            )
        except Exception as exc:
            blockers = [f"本机验收完成检查无法完成：{type(exc).__name__}"]
    if blockers:
        print("本机真实 Trace 验收未通过：")
        for blocker in dict.fromkeys(blockers):
            print(f"- {blocker}")
        return 2
    print("本机合成身份的真实网关与 Trace 证据齐全。")
    print("这不代表生产 IdP OAuth 或 search_knowledge 检索验收通过。")
    return 0


def start_isolated_stack() -> int:
    """仅在两阶段启动门禁通过后构建并启动专用验收栈。"""
    ok, blockers, head, detail = static_check()
    if not ok:
        print("静态检查拒绝启动：")
        for blocker in blockers:
            print(f"- {blocker}")
        return 2

    try:
        issuer_host = _host_from_url("MCP_ACCEPTANCE_IDP_ISSUER_URL")
        introspection_host = _host_from_url(
            "MCP_ACCEPTANCE_IDP_INTROSPECTION_URL"
        )
        _head, fingerprint = candidate_fingerprint()
        blockers = evaluate_startup_gate(
            _readiness(), fingerprint, _allowed_hosts(), issuer_host,
            introspection_host, PROBE_RESULT_FILE,
        )
    except Exception as exc:
        blockers = [f"启动前检查无法完成：{type(exc).__name__}"]
    if blockers:
        print("启动前条件未通过；没有调用 Docker：")
        for blocker in dict.fromkeys(blockers):
            print(f"- {blocker}")
        return 2

    env_file_raw = os.getenv("MCP_ACCEPTANCE_ENV_FILE", "").strip()
    if not env_file_raw:
        print("未指定仓库外的隔离变量文件；没有调用 Docker。")
        return 2
    env_file = Path(env_file_raw).expanduser().resolve()
    try:
        env_file.relative_to(ROOT)
        inside_repository = True
    except ValueError:
        inside_repository = False
    if (
        inside_repository
        or not env_file.is_file()
        or env_file.name.lower() in {".env", ".env.production", "env.production"}
        or "production" in str(env_file).lower()
    ):
        print("隔离变量文件必须存在于仓库外且不能是生产配置；没有调用 Docker。")
        return 2

    compose_env = os.environ.copy()
    for key in tuple(compose_env):
        if key.startswith("MCP_ACCEPTANCE_") and key not in {
            "MCP_ACCEPTANCE_SOURCE_SHA256",
            "MCP_ACCEPTANCE_IDP_ISSUER_URL",
            "MCP_ACCEPTANCE_IDP_INTROSPECTION_URL",
        }:
            compose_env.pop(key, None)
    compose_env["COMPOSE_DISABLE_ENV_FILE"] = "1"
    base = [
        "docker", "compose", "--project-name", PROJECT_NAME,
        "--file", str(COMPOSE_FILE), "--env-file", str(env_file),
    ]
    config = subprocess.run(
        [*base, "--profile", "acceptance", "config", "--quiet"],
        cwd=ROOT, env=compose_env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
    )
    if config.returncode != 0:
        print("隔离 Compose 配置检查失败；错误输出已隐藏以免泄漏环境值。")
        return 2

    print(f"启动隔离验收栈：base={head} source_sha256={detail.split(';')[0]}")
    return subprocess.run(
        [*base, "--profile", "acceptance", "up", "--build", "-d"],
        cwd=ROOT, env=compose_env, check=False,
    ).returncode


def main() -> int:
    parser = argparse.ArgumentParser(description="MCP 隔离验收门禁")
    parser.add_argument(
        "--container-gate",
        choices=("probe", "app", "local-idp-config", "local-idp-ready"),
        help="容器内探针阶段或 API/MCP 启动阶段门禁",
    )
    parser.add_argument(
        "--startup-check", action="store_true",
        help="只检查 API/MCP 启动条件，不启动容器",
    )
    parser.add_argument(
        "--completion-check", action="store_true",
        help="只检查真实验收完成证据，不修改 readiness",
    )
    parser.add_argument(
        "--local-profile-check", action="store_true",
        help="只检查本机合成 IdP profile 配置，不启动容器",
    )
    parser.add_argument(
        "--local-completion-check", action="store_true",
        help="只检查本机合成身份的真实 Trace 验收证据",
    )
    parser.add_argument(
        "--start", action="store_true",
        help="通过全部启动前条件后构建并启动专用验收栈",
    )
    args = parser.parse_args()

    if args.container_gate:
        return container_gate(args.container_gate)
    if args.startup_check:
        return startup_check()
    if args.completion_check:
        return completion_check()
    if args.local_profile_check:
        return local_profile_check()
    if args.local_completion_check:
        return local_completion_check()
    if args.start:
        return start_isolated_stack()

    ok, blockers, head, detail = static_check()
    if not ok:
        print("隔离验收静态预检失败：")
        for blocker in blockers:
            print(f"- {blocker}")
        return 2

    source_sha, *notes = detail.split(";", 1)
    print(f"静态预检通过；基线 HEAD={head}；候选源码 SHA-256={source_sha}")
    for note in notes:
        print(note.strip())
    print("当前只完成静态检查；未启动容器或证明真实验收通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
