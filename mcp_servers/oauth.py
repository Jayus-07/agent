"""MCP Streamable HTTP 的 OAuth 资源服务器边界。

本服务只验证身份提供方签发的访问令牌，不签发令牌，也不把令牌交给模型。
生产环境使用 RFC 7662 introspection；scope、audience、用户和租户都在服务端校验。
"""
from __future__ import annotations

import os
import re
import time
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from pydantic import AnyHttpUrl

from mcp_servers.domains import (
    MCP_DOMAIN_NAMES,
    normalize_mcp_domain,
    public_mcp_path,
)

_TENANT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")


@dataclass(frozen=True)
class MCPUserIdentity:
    """已验证令牌中供项目授权链使用的最小身份。"""

    user_id: str
    tenant_id: str
    roles: tuple[str, ...] = ()
    permissions: tuple[str, ...] | None = None
    department: str = ""
    client_id: str = ""


@dataclass(frozen=True)
class MCPOAuthConfig:
    issuer_url: str
    resource_url: str
    introspection_url: str
    client_id: str
    client_secret: str
    audience: tuple[str, ...]
    required_scopes: tuple[str, ...]
    domain: str = "all"
    client_auth_method: str = "client_secret_basic"
    user_claim: str = "sub"
    tenant_claim: str = "tenant_id"
    roles_claim: str = "roles"
    permissions_claim: str = "permissions"
    department_claim: str = "dept"
    max_token_ttl_seconds: int = 3600
    ca_bundle: str | None = None


class MCPAuthorizationUnavailableError(RuntimeError):
    """身份提供方无法校验令牌；调用必须拒绝并提示稍后重试。"""


_verified_identity: ContextVar[MCPUserIdentity | None] = ContextVar(
    "mcp_verified_identity", default=None,
)


def get_verified_identity() -> MCPUserIdentity | None:
    """读取当前 MCP HTTP 请求已验证的用户身份。"""
    return _verified_identity.get()


def clear_verified_identity() -> None:
    """清除当前请求身份，防止 ASGI worker 复用时串到下一请求。"""
    _verified_identity.set(None)


def _required_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"OAuth MCP 配置缺少 {name}；标准 MCP 入口拒绝启动")
    return value


def _contains_foreign_domain_scope(scopes: tuple[str, ...], domain: str) -> bool:
    """分域资源服务器拒绝其他 MCP 域的基础 scope 及其子 scope。"""
    if domain == "all":
        return False
    foreign_prefixes = tuple(
        f"mcp:{other_domain}".casefold()
        for other_domain in MCP_DOMAIN_NAMES
        if other_domain != domain
    )
    return any(
        scope.casefold() == prefix
        or scope.casefold().startswith(f"{prefix}:")
        for scope in scopes
        for prefix in foreign_prefixes
    )


def _https_url(name: str, value: str, *, production: bool) -> str:
    requirement = "有效 HTTPS URL" if production else "有效 HTTP(S) URL"
    try:
        parsed = urlparse(value)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        raise RuntimeError(f"{name} 必须是{requirement}") from None
    allowed_schemes = {"https"} if production else {"http", "https"}
    if (
        parsed.scheme not in allowed_schemes
        or not parsed.netloc
        or not hostname
        or (port is not None and port <= 0)
    ):
        raise RuntimeError(f"{name} 必须是{requirement}")
    if parsed.username or parsed.password or parsed.fragment:
        raise RuntimeError(f"{name} 不允许包含用户信息或 fragment")
    if production and (parsed.query or parsed.params):
        raise RuntimeError(f"{name} 必须是{requirement}")
    return value.rstrip("/")


def protocol_auth_mode(environment: str) -> str:
    """生产/预发仅允许 OAuth；本地开发保留 API Key 联调模式。"""
    env_name = str(environment or "").strip().lower()
    production_like = env_name in {"staging", "stage", "production", "prod"}
    mode = os.getenv("MCP_PROTOCOL_AUTH_MODE", "").strip().lower()
    if not mode:
        mode = "oauth" if production_like else "api_key"
    if mode not in {"oauth", "api_key"}:
        raise RuntimeError("MCP_PROTOCOL_AUTH_MODE 只允许 oauth 或 api_key")
    if production_like and mode != "oauth":
        raise RuntimeError("staging/production 的标准 MCP 入口必须使用 OAuth 资源服务器")
    return mode


def load_oauth_config(environment: str) -> MCPOAuthConfig:
    """读取并校验 OAuth 资源服务器配置；密钥只留在服务进程内。"""
    env_name = str(environment or "").strip().lower()
    production = env_name in {"staging", "stage", "production", "prod"}
    issuer = _https_url(
        "MCP_OAUTH_ISSUER_URL", _required_env("MCP_OAUTH_ISSUER_URL"),
        production=production,
    )
    resource = _https_url(
        "MCP_OAUTH_RESOURCE_URL", _required_env("MCP_OAUTH_RESOURCE_URL"),
        production=production,
    )
    configured_domain = os.getenv("MCP_SERVER_DOMAIN", "all")
    try:
        domain = normalize_mcp_domain(configured_domain)
        expected_path = public_mcp_path(domain)
    except ValueError as exc:
        raise RuntimeError(str(exc)) from exc
    if urlparse(resource).path.rstrip("/") != expected_path:
        raise RuntimeError(
            "MCP_OAUTH_RESOURCE_URL 的公开路径必须与 MCP_SERVER_DOMAIN 一致："
            f"{expected_path}（当前域 {normalize_mcp_domain(configured_domain)}）"
        )
    introspection = _https_url(
        "MCP_OAUTH_INTROSPECTION_URL",
        _required_env("MCP_OAUTH_INTROSPECTION_URL"),
        production=production,
    )
    client_id = _required_env("MCP_OAUTH_CLIENT_ID")
    client_secret = _required_env("MCP_OAUTH_CLIENT_SECRET")
    audience_raw = os.getenv("MCP_OAUTH_AUDIENCES", "").strip() or resource
    audiences = tuple(
        item.strip()
        for item in audience_raw.split(",")
        if item.strip()
    )
    scope_env = (
        "MCP_OAUTH_REQUIRED_SCOPES"
        if domain == "all"
        else f"MCP_OAUTH_REQUIRED_SCOPES_{domain.upper()}"
    )
    default_scope = "mcp:tools" if domain == "all" else f"mcp:{domain}"
    scope_value = os.getenv(scope_env, default_scope).strip()
    if not scope_value:
        raise RuntimeError(f"{scope_env} 不能为空；MCP OAuth 启动已拒绝")
    scopes = tuple(dict.fromkeys(
        item.strip() for item in scope_value.split() if item.strip()
    ))
    if not audiences or not scopes:
        raise RuntimeError("MCP_OAUTH_AUDIENCES 与 MCP_OAUTH_REQUIRED_SCOPES 不能为空")
    if domain == "all" and not any(
        scope.casefold() == "mcp:tools" for scope in scopes
    ):
        raise RuntimeError(
            f"{scope_env} 在 MCP_SERVER_DOMAIN=all 时必须包含全域 scope mcp:tools"
        )
    if domain != "all" and any(scope.casefold() == "mcp:tools" for scope in scopes):
        raise RuntimeError(f"{scope_env} 不能包含全域 scope mcp:tools")
    if _contains_foreign_domain_scope(scopes, domain):
        raise RuntimeError(f"{scope_env} 不能包含其他 MCP 域的 scope")
    auth_method = os.getenv(
        "MCP_OAUTH_CLIENT_AUTH_METHOD", "client_secret_basic",
    ).strip().lower()
    if auth_method not in {"client_secret_basic", "client_secret_post"}:
        raise RuntimeError(
            "MCP_OAUTH_CLIENT_AUTH_METHOD 只允许 client_secret_basic 或 client_secret_post"
        )
    try:
        max_ttl = int(os.getenv("MCP_OAUTH_MAX_TOKEN_TTL_SECONDS", "3600"))
    except ValueError as exc:
        raise RuntimeError("MCP_OAUTH_MAX_TOKEN_TTL_SECONDS 必须是正整数") from exc
    if not 60 <= max_ttl <= 86400:
        raise RuntimeError("MCP_OAUTH_MAX_TOKEN_TTL_SECONDS 必须在 60 到 86400 之间")
    ca_bundle_raw = os.getenv("MCP_OAUTH_CA_BUNDLE", "").strip()
    ca_bundle = None
    if ca_bundle_raw:
        ca_path = Path(ca_bundle_raw)
        if not ca_path.is_absolute() or not ca_path.is_file():
            raise RuntimeError(
                "MCP_OAUTH_CA_BUNDLE 必须指向存在的绝对 CA 文件"
            )
        ca_bundle = str(ca_path)
    return MCPOAuthConfig(
        issuer_url=issuer,
        resource_url=resource,
        introspection_url=introspection,
        client_id=client_id,
        client_secret=client_secret,
        audience=audiences,
        required_scopes=scopes,
        domain=domain,
        client_auth_method=auth_method,
        user_claim=os.getenv("MCP_OAUTH_USER_CLAIM", "sub").strip() or "sub",
        tenant_claim=os.getenv("MCP_OAUTH_TENANT_CLAIM", "tenant_id").strip() or "tenant_id",
        roles_claim=os.getenv("MCP_OAUTH_ROLES_CLAIM", "roles").strip() or "roles",
        permissions_claim=os.getenv(
            "MCP_OAUTH_PERMISSIONS_CLAIM", "permissions",
        ).strip() or "permissions",
        department_claim=os.getenv("MCP_OAUTH_DEPARTMENT_CLAIM", "dept").strip() or "dept",
        max_token_ttl_seconds=max_ttl,
        ca_bundle=ca_bundle,
    )


def auth_settings(config: MCPOAuthConfig) -> AuthSettings:
    """让 MCP SDK 提供标准挑战头和 RFC 9728 资源元数据。"""
    return AuthSettings(
        issuer_url=AnyHttpUrl(config.issuer_url),
        resource_server_url=AnyHttpUrl(config.resource_url),
        required_scopes=list(config.required_scopes),
        validate_token_resource=True,
    )


def _claim_list(value: Any, *, separators: str = ",") -> tuple[str, ...]:
    if isinstance(value, str):
        values = re.split(r"[\s,]+", value)
    elif isinstance(value, (list, tuple, set)):
        values = value
    else:
        return ()
    return tuple(dict.fromkeys(
        str(item).strip() for item in values if str(item).strip()
    ))


def _audience_values(value: Any) -> set[str]:
    return set(_claim_list(value))


class OAuthIntrospectionVerifier(TokenVerifier):
    """通过外部 OAuth AS 的 RFC 7662 introspection 验证 access token。"""

    def __init__(
        self,
        config: MCPOAuthConfig,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._config = config
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(5.0, connect=2.0),
            follow_redirects=False,
            trust_env=False,
            verify=config.ca_bundle or True,
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def verify_token(self, token: str) -> AccessToken | None:
        """验证令牌并绑定本请求身份；无效凭证不泄露令牌或 claim 内容。"""
        _verified_identity.set(None)
        if not token or len(token) > 16_384:
            return None
        form = {"token": token, "token_type_hint": "access_token"}
        auth = None
        if self._config.client_auth_method == "client_secret_basic":
            auth = (self._config.client_id, self._config.client_secret)
        else:
            form["client_id"] = self._config.client_id
            form["client_secret"] = self._config.client_secret
        try:
            response = await self._client.post(
                self._config.introspection_url,
                data=form,
                auth=auth,
                headers={"Accept": "application/json"},
            )
            response.raise_for_status()
            payload = response.json()
        except (httpx.TimeoutException, httpx.TransportError, httpx.HTTPStatusError) as exc:
            raise MCPAuthorizationUnavailableError(
                "OAuth introspection 服务暂不可用",
            ) from exc
        except ValueError as exc:
            raise MCPAuthorizationUnavailableError(
                "OAuth introspection 响应不是有效 JSON",
            ) from exc
        if not isinstance(payload, dict):
            raise MCPAuthorizationUnavailableError(
                "OAuth introspection 响应格式无效"
            )
        if payload.get("active") is not True:
            return None

        now = int(time.time())
        try:
            expires_at = int(payload.get("exp", 0))
        except (TypeError, ValueError):
            return None
        if expires_at <= now or expires_at - now > self._config.max_token_ttl_seconds:
            return None
        issuer = str(payload.get("iss") or "").rstrip("/")
        if not issuer or issuer != self._config.issuer_url.rstrip("/"):
            return None
        if not (_audience_values(payload.get("aud")) & set(self._config.audience)):
            return None

        scopes = _claim_list(payload.get("scope"))
        if not set(self._config.required_scopes).issubset(scopes):
            return None
        if self._config.domain != "all" and any(
            scope.casefold() == "mcp:tools" for scope in scopes
        ):
            return None
        if _contains_foreign_domain_scope(scopes, self._config.domain):
            return None
        user_id = str(payload.get(self._config.user_claim) or "").strip()
        tenant_id = str(payload.get(self._config.tenant_claim) or "").strip()
        client_id = str(payload.get("client_id") or "").strip()
        if (
            not user_id
            or len(user_id) > 255
            or not client_id
            or not _TENANT_ID_RE.fullmatch(tenant_id)
        ):
            return None

        permissions = _claim_list(payload.get(self._config.permissions_claim))
        identity = MCPUserIdentity(
            user_id=user_id,
            tenant_id=tenant_id,
            roles=_claim_list(payload.get(self._config.roles_claim)),
            permissions=permissions or None,
            department=str(payload.get(self._config.department_claim) or "").strip()[:128],
            client_id=client_id,
        )
        _verified_identity.set(identity)
        return AccessToken(
            token=token,
            client_id=client_id,
            scopes=list(scopes),
            expires_at=expires_at,
            resource=self._config.resource_url,
        )


__all__ = [
    "MCPAuthorizationUnavailableError",
    "MCPOAuthConfig",
    "MCPUserIdentity",
    "OAuthIntrospectionVerifier",
    "auth_settings",
    "clear_verified_identity",
    "get_verified_identity",
    "load_oauth_config",
    "protocol_auth_mode",
]
