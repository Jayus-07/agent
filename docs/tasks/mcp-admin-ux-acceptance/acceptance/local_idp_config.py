"""只为本机 MCP 验收生成隔离的 APISIX 租户配置。"""
from __future__ import annotations

import ipaddress
import re
import ssl
import time
from pathlib import Path
from urllib.parse import urlsplit

try:
    ROOT = Path(__file__).resolve().parents[4]
except IndexError:
    ROOT = Path("/")
ACCEPTANCE_DIR = Path(__file__).resolve().parent
BASE_APISIX_FILE = ROOT / "apisix" / "apisix.yaml"
OUTPUT_FILE = ACCEPTANCE_DIR / "runtime" / "apisix.local.yaml"
LOCAL_TENANT_ID = "mcp-acceptance-tenant"
LOCAL_IDP_PUBLIC_BASE_URL = "https://127.0.0.1:18543"
LOCAL_IDP_INTERNAL_BASE_URL = "https://local-idp:18543"
LOCAL_IDP_ISSUER_URL = (
    LOCAL_IDP_PUBLIC_BASE_URL + "/realms/mcp-acceptance"
)
LOCAL_IDP_PUBLIC_INTROSPECTION_URL = (
    LOCAL_IDP_ISSUER_URL
    + "/protocol/openid-connect/token/introspect"
)
LOCAL_IDP_INTROSPECTION_URL = (
    LOCAL_IDP_INTERNAL_BASE_URL
    + "/realms/mcp-acceptance/protocol/openid-connect/token/introspect"
)
LOCAL_IDP_INTERNAL_DISCOVERY_URL = (
    LOCAL_IDP_INTERNAL_BASE_URL
    + "/realms/mcp-acceptance/.well-known/openid-configuration"
)
LOCAL_IDP_CA_BUNDLE_PATH = "/acceptance/tls/ca.pem"
LOCAL_IDP_USERS_FILE = (
    ACCEPTANCE_DIR / "keycloak" / "mcp-acceptance-users-0.json"
)
LOCAL_IDP_TEST_USERNAME = "mcp-acceptance-user"
LOCAL_IDP_TEST_PASSWORD_PLACEHOLDER = "${MCP_ACCEPTANCE_IDP_TEST_PASSWORD}"
LOCAL_IDP_EXPECTED_CERTIFICATE_SANS = (
    ("IP Address", "127.0.0.1"),
    ("DNS", "local-idp"),
)
LOCAL_MCP_RESOURCE_URL = (
    "http://127.0.0.1:19090/mcp/domains/knowledge"
)
LOCAL_INTROSPECTION_CLIENT_ID = "mcp-resource-introspector"
LOCAL_INSPECTOR_CLIENT_ID = "mcp-acceptance-inspector"
LOCAL_IDP_AUDIENCES = (
    f"{LOCAL_INTROSPECTION_CLIENT_ID},{LOCAL_MCP_RESOURCE_URL}"
)
LOCAL_INSPECTOR_REDIRECT_URI = "http://127.0.0.1:6274/oauth/callback"
LOCAL_INSPECTOR_WEB_ORIGIN = "http://127.0.0.1:6274"
TENANT_ROUTE_IDS = (
    "auth-service",
    "sys-register",
    "sys-register-captcha",
)


def validate_local_realm(realm: dict) -> list[str]:
    """检查 Keycloak realm 是否满足当前 MCP OAuth introspection 契约。"""
    blockers: list[str] = []
    if realm.get("realm") != "mcp-acceptance" or realm.get("enabled") is not True:
        blockers.append("本机 Keycloak realm 名称或启用状态不匹配")
    if realm.get("sslRequired") != "all":
        blockers.append("本机 Keycloak realm 必须强制 HTTPS")
    if realm.get("registrationAllowed") is not False:
        blockers.append("本机 Keycloak realm 不得开放自助注册")
    if realm.get("users") != []:
        blockers.append("realm 文件不得携带固定用户或用户口令")

    clients = {
        item.get("clientId"): item
        for item in realm.get("clients", [])
        if isinstance(item, dict)
    }
    introspection_client = clients.get(LOCAL_INTROSPECTION_CLIENT_ID, {})
    if (
        introspection_client.get("publicClient") is not False
        or introspection_client.get("standardFlowEnabled") is not False
        or introspection_client.get("directAccessGrantsEnabled") is not False
        or introspection_client.get("secret")
        != "${MCP_ACCEPTANCE_IDP_CLIENT_SECRET}"
    ):
        blockers.append("introspection 必须使用保密客户端与外部注入密钥")

    inspector_client = clients.get(LOCAL_INSPECTOR_CLIENT_ID, {})
    inspector_scopes = set(inspector_client.get("optionalClientScopes", []))
    if (
        inspector_client.get("publicClient") is not True
        or inspector_client.get("standardFlowEnabled") is not True
        or inspector_client.get("directAccessGrantsEnabled") is not False
        or inspector_client.get("attributes", {}).get(
            "pkce.code.challenge.method"
        ) != "S256"
        or LOCAL_INSPECTOR_REDIRECT_URI
        not in inspector_client.get("redirectUris", [])
        or LOCAL_INSPECTOR_WEB_ORIGIN
        not in inspector_client.get("webOrigins", [])
        or "mcp:knowledge" not in inspector_scopes
        or "mcp-resource-introspection"
        not in inspector_client.get("defaultClientScopes", [])
    ):
        blockers.append("MCP 测试客户端缺少授权码 PKCE、回调或最小 scope 配置")

    scopes = {
        item.get("name"): item
        for item in realm.get("clientScopes", [])
        if isinstance(item, dict)
    }
    knowledge_scope = scopes.get("mcp:knowledge", {})
    mapper_configs = {
        item.get("name"): item.get("config", {})
        for item in knowledge_scope.get("protocolMappers", [])
        if isinstance(item, dict)
    }
    resource_audiences = [
        config for config in mapper_configs.values()
        if config.get("included.custom.audience") == LOCAL_MCP_RESOURCE_URL
        and config.get("introspection.token.claim") == "true"
    ]
    tenant_mappers = [
        config for config in mapper_configs.values()
        if config.get("user.attribute") == "tenant_id"
        and config.get("claim.name") == "tenant_id"
        and config.get("introspection.token.claim") == "true"
    ]
    department_mappers = [
        config for config in mapper_configs.values()
        if config.get("user.attribute") == "dept"
        and config.get("claim.name") == "dept"
        and config.get("introspection.token.claim") == "true"
    ]
    if (
        knowledge_scope.get("attributes", {}).get("include.in.token.scope")
        != "true"
        or not resource_audiences
        or not tenant_mappers
        or not department_mappers
    ):
        blockers.append(
            "mcp:knowledge scope 缺少资源 audience、tenant_id、dept introspection claims"
        )

    introspection_scope = scopes.get("mcp-resource-introspection", {})
    introspection_audience = [
        item.get("config", {})
        for item in introspection_scope.get("protocolMappers", [])
        if isinstance(item, dict)
        and item.get("config", {}).get("included.client.audience")
        == LOCAL_INTROSPECTION_CLIENT_ID
        and item.get("config", {}).get("introspection.token.claim") == "true"
    ]
    if not introspection_audience:
        blockers.append(
            "每个 MCP token 都必须把 introspection 客户端放进 aud"
        )
    return blockers


def validate_local_user_import(user_import: dict) -> list[str]:
    """检查只有一条合成租户用户且口令必须从外部环境注入。"""
    expected_user = {
        "username": LOCAL_IDP_TEST_USERNAME,
        "enabled": True,
        "attributes": {
            "tenant_id": [LOCAL_TENANT_ID],
            "dept": ["general"],
        },
        "credentials": [
            {
                "type": "password",
                "value": LOCAL_IDP_TEST_PASSWORD_PLACEHOLDER,
                "temporary": False,
            }
        ],
    }
    if (
        not isinstance(user_import, dict)
        or user_import.get("realm") != "mcp-acceptance"
        or user_import.get("users") != [expected_user]
    ):
        return ["本机 Keycloak 用户导入文件必须只含合成测试用户和外部口令占位符"]
    return []


def validate_local_idp_urls(
    issuer_url: str,
    introspection_url: str,
    discovery_url: str = LOCAL_IDP_INTERNAL_DISCOVERY_URL,
) -> list[str]:
    """只允许浏览器走回环 IP、容器走 Compose 内部 HTTPS 服务名。"""
    blockers: list[str] = []
    try:
        issuer = urlsplit(issuer_url)
        issuer_ip = ipaddress.ip_address(issuer.hostname or "")
        issuer_is_loopback = (
            issuer.scheme == "https"
            and issuer_ip.is_loopback
            and issuer.hostname == "127.0.0.1"
            and issuer.port == 18543
            and issuer.path == "/realms/mcp-acceptance"
            and not issuer.username
            and not issuer.password
            and not issuer.query
            and not issuer.fragment
        )
    except ValueError:
        issuer_is_loopback = False
    if not issuer_is_loopback or issuer_url != LOCAL_IDP_ISSUER_URL:
        blockers.append(
            "浏览器 IdP issuer 必须是 https://127.0.0.1:18543 的固定回环地址"
        )

    try:
        introspection = urlsplit(introspection_url)
        internal_target = (
            introspection.scheme == "https"
            and introspection.hostname == "local-idp"
            and introspection.port == 18543
            and introspection.path == (
                "/realms/mcp-acceptance/protocol/openid-connect/token/introspect"
            )
            and not introspection.username
            and not introspection.password
            and not introspection.query
            and not introspection.fragment
        )
    except ValueError:
        internal_target = False
    if not internal_target or introspection_url != LOCAL_IDP_INTROSPECTION_URL:
        blockers.append(
            "MCP introspection 必须走 HTTPS Compose 内部服务 local-idp:18543"
        )

    try:
        discovery = urlsplit(discovery_url)
        internal_discovery = (
            discovery.scheme == "https"
            and discovery.hostname == "local-idp"
            and discovery.port == 18543
            and discovery.path == (
                "/realms/mcp-acceptance/.well-known/openid-configuration"
            )
            and not discovery.username
            and not discovery.password
            and not discovery.query
            and not discovery.fragment
        )
    except ValueError:
        internal_discovery = False
    if (
        not internal_discovery
        or discovery_url != LOCAL_IDP_INTERNAL_DISCOVERY_URL
    ):
        blockers.append(
            "IdP discovery 必须走 HTTPS Compose 内部服务 local-idp:18543"
        )
    return blockers


def validate_local_tls_sans(
    subject_alt_names: tuple[tuple[str, str], ...] | list[tuple[str, str]],
) -> list[str]:
    """服务器证书必须覆盖浏览器 IP 与容器内服务名。"""
    actual = set(subject_alt_names)
    missing = [san for san in LOCAL_IDP_EXPECTED_CERTIFICATE_SANS if san not in actual]
    if missing:
        return [
            "本机 IdP 证书 SAN 必须同时包含 IP:127.0.0.1 与 DNS:local-idp"
        ]
    return []


def validate_local_tls_artifacts(tls_dir: Path) -> list[str]:
    """在无网络的启动门禁中检查临时证书、私钥、CA 与必要 SAN。"""
    certificate_path = tls_dir / "server.crt"
    private_key_path = tls_dir / "server.key"
    ca_path = tls_dir / "ca.pem"
    if not all(path.is_file() for path in (certificate_path, private_key_path, ca_path)):
        return ["仓库外 TLS 目录必须包含 server.crt、server.key 和 ca.pem"]
    try:
        certificate = ssl._ssl._test_decode_cert(str(certificate_path))
        names = certificate.get("subjectAltName", ())
        blockers = validate_local_tls_sans(names)
        now = time.time()
        not_before = ssl.cert_time_to_seconds(certificate["notBefore"])
        not_after = ssl.cert_time_to_seconds(certificate["notAfter"])
        if now < not_before or now >= not_after:
            blockers.append("本机 IdP 服务器证书尚未生效或已经过期")
        ssl.create_default_context(cafile=str(ca_path))
        server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server_context.load_cert_chain(
            certfile=str(certificate_path), keyfile=str(private_key_path),
        )
    except (AttributeError, OSError, ssl.SSLError, KeyError, ValueError):
        return ["本机 IdP TLS 证书、私钥或专用 CA 文件无效"]
    return blockers


def render_local_apisix(source: str) -> str:
    """只改三个匿名登录/注册路由的可信租户注入值。"""
    lines = source.splitlines(keepends=True)
    route_starts: dict[str, int] = {}
    for index, line in enumerate(lines):
        match = re.match(r"^  - id: ([A-Za-z0-9_-]+)\s*$", line.rstrip("\r\n"))
        if match:
            route_id = match.group(1)
            if route_id in TENANT_ROUTE_IDS:
                if route_id in route_starts:
                    raise ValueError("APISIX 本机租户路由 ID 重复")
                route_starts[route_id] = index
    if set(route_starts) != set(TENANT_ROUTE_IDS):
        raise ValueError("APISIX 缺少本机验收需要的认证/注册路由")

    rendered = list(lines)
    for route_id in TENANT_ROUTE_IDS:
        start = route_starts[route_id]
        end = len(rendered)
        for index in range(start + 1, len(rendered)):
            if re.match(r"^  - id: ", rendered[index]):
                end = index
                break
            if re.match(r"^[A-Za-z0-9_-]+:\s*(?:#.*)?(?:\r?\n)?$", rendered[index]):
                end = index
                break

        route_lines = rendered[start:end]
        matching = [
            index for index, line in enumerate(route_lines)
            if re.fullmatch(
                r'\s+X-Tenant-Id:\s*"default"\s*(?:\r?\n)?',
                line,
            )
        ]
        if len(matching) != 1:
            raise ValueError(
                f"APISIX 路由 {route_id} 的可信租户配置不是唯一的预期值"
            )
        line_index = start + matching[0]
        newline = "\r\n" if rendered[line_index].endswith("\r\n") else (
            "\n" if rendered[line_index].endswith("\n") else ""
        )
        rendered[line_index] = (
            f'            X-Tenant-Id: "{LOCAL_TENANT_ID}"{newline}'
        )

    result = "".join(rendered)
    expected_rewrites = result.count(f'X-Tenant-Id: "{LOCAL_TENANT_ID}"')
    if expected_rewrites != len(TENANT_ROUTE_IDS):
        raise ValueError("APISIX 本机配置租户注入数量不符合预期")
    return result


def validate_local_apisix(source: str, rendered: str) -> list[str]:
    """确保运行用 APISIX 仅与当前主配置相差三个租户头。"""
    try:
        expected = render_local_apisix(source)
    except ValueError as exc:
        return [str(exc)]
    if rendered != expected:
        return ["生成的本机 APISIX 配置与当前主配置差异超出指定租户头"]
    return []


def write_local_apisix() -> Path:
    """按当前仓库配置生成仅供隔离 Compose 使用的临时文件。"""
    source = BASE_APISIX_FILE.read_text(encoding="utf-8")
    output = render_local_apisix(source)
    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_FILE.write_text(output, encoding="utf-8", newline="")
    return OUTPUT_FILE


if __name__ == "__main__":
    path = write_local_apisix()
    print(f"已生成本机验收 APISIX 配置：{path}")
