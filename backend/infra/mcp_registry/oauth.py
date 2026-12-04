"""外部 MCP 连接的 OAuth 2.0 Token Exchange（用户身份委托）。"""
from __future__ import annotations

import json
import os
import re
from urllib.parse import urlparse

from backend.config.mcp import validate_mcp_egress_url
from backend.tools.url_guard import (
    UrlBlockedError,
    assert_url_allowed_and_resolve,
)


class McpOAuthExchangeError(RuntimeError):
    """安全收口后的委托令牌错误，不包含令牌、密钥或上游响应正文。"""


_ACCESS_TOKEN_TYPE = "urn:ietf:params:oauth:token-type:access_token"
_BEARER_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9._~+/-]+=*$")


def _resolve_oauth_endpoint(
    token_url: str,
    *,
    network_scope: str,
    environment: str | None = None,
) -> tuple[str, tuple[str, ...]]:
    """出站白名单和 DNS/SSRF 校验；部署环境还要求 TLS。"""
    env = str(environment or os.getenv("ENVIRONMENT", "development")).lower()
    parsed = urlparse(str(token_url or ""))
    if parsed.scheme.lower() != "https" and env not in {
        "development", "dev", "testing", "test",
    }:
        raise McpOAuthExchangeError("oauth_endpoint_requires_https")
    try:
        validate_mcp_egress_url(token_url, environment=env)
        validated_url, addresses = assert_url_allowed_and_resolve(
            token_url,
            allow_private=(network_scope == "private"),
            allow_trusted_hosts=False,
        )
    except (ValueError, UrlBlockedError):
        raise McpOAuthExchangeError("oauth_endpoint_not_allowed") from None
    if parsed.username or parsed.password or parsed.fragment:
        raise McpOAuthExchangeError("oauth_endpoint_invalid")
    return validated_url, addresses


def validate_oauth_endpoint(
    token_url: str,
    *,
    network_scope: str,
    environment: str | None = None,
) -> str:
    """校验 OBO Token URL，保留只需校验 URL 的登记端接口。"""
    return _resolve_oauth_endpoint(
        token_url, network_scope=network_scope, environment=environment,
    )[0]


def _request_token(
    token_url: str,
    *,
    client_id: str,
    client_secret: str,
    form: dict[str, str],
    timeout_s: float,
    pinned_addresses: tuple[str, ...] | None = None,
    allow_private: bool = False,
) -> tuple[int, bytes]:
    import httpx

    transport = None
    if pinned_addresses is not None:
        from backend.infra.mcp_pinned_transport import (
            create_pinned_sync_transport,
        )

        host = urlparse(token_url).hostname
        if not host:
            raise McpOAuthExchangeError("oauth_endpoint_invalid")
        transport = create_pinned_sync_transport(
            host, pinned_addresses, allow_private=allow_private,
        )

    with httpx.Client(
        transport=transport,
        trust_env=False,
        timeout=timeout_s,
        follow_redirects=False,
    ) as client:
        with client.stream(
            "POST",
            token_url,
            data=form,
            auth=(client_id, client_secret),
            headers={"Accept": "application/json"},
        ) as response:
            chunks = []
            total = 0
            for chunk in response.iter_bytes():
                total += len(chunk)
                if total > 65536:
                    return response.status_code, b" " * 65537
                chunks.append(chunk)
    return response.status_code, b"".join(chunks)


def exchange_on_behalf_of(
    *,
    token_url: str,
    client_id: str,
    client_secret: str,
    audience: str,
    scope: str,
    subject_token: str,
    network_scope: str,
    timeout_s: float = 8.0,
    request_fn=None,
) -> dict[str, str]:
    """按 RFC 8693 交换用户 token，返回仅供本次上游请求使用的 Authorization 头。"""
    requested_scope = " ".join(str(scope or "").split())
    if not subject_token or not client_id or not client_secret or not audience:
        raise McpOAuthExchangeError("oauth_delegation_context_missing")
    if not requested_scope:
        raise McpOAuthExchangeError("oauth_delegation_scope_missing")
    endpoint, pinned_addresses = _resolve_oauth_endpoint(
        token_url, network_scope=network_scope,
    )
    form = {
        "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
        "subject_token": subject_token,
        "subject_token_type": "urn:ietf:params:oauth:token-type:access_token",
        "requested_token_type": "urn:ietf:params:oauth:token-type:access_token",
        "audience": audience,
        "scope": requested_scope,
    }
    try:
        request = request_fn or _request_token
        request_kwargs = dict(
            client_id=client_id,
            client_secret=client_secret,
            form=form,
            timeout_s=max(1.0, min(float(timeout_s), 15.0)),
        )
        if request_fn is None:
            request_kwargs["pinned_addresses"] = pinned_addresses
            request_kwargs["allow_private"] = network_scope == "private"
        status, content = request(
            endpoint,
            **request_kwargs,
        )
    except Exception:
        raise McpOAuthExchangeError("oauth_exchange_unavailable") from None
    if status < 200 or status >= 300 or len(content) > 65536:
        raise McpOAuthExchangeError("oauth_exchange_rejected")
    try:
        payload = json.loads(content.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise McpOAuthExchangeError("oauth_exchange_invalid_response") from None
    if not isinstance(payload, dict):
        raise McpOAuthExchangeError("oauth_exchange_invalid_response")
    access_token = payload.get("access_token")
    issued_token_type = payload.get("issued_token_type")
    token_type = str(payload.get("token_type") or "").lower()
    try:
        expires_in = int(payload.get("expires_in") or 0)
    except (TypeError, ValueError):
        expires_in = 0
    if (
        not isinstance(access_token, str)
        or not access_token
        or len(access_token) > 8192
        or not _BEARER_TOKEN_PATTERN.fullmatch(access_token)
        or issued_token_type != _ACCESS_TOKEN_TYPE
        or token_type != "bearer"
        or not 1 <= expires_in <= 3600
    ):
        raise McpOAuthExchangeError("oauth_exchange_invalid_response")
    if "scope" in payload:
        issued_scope = payload.get("scope")
        issued_scopes = (
            set(issued_scope.split()) if isinstance(issued_scope, str) else set()
        )
        if (
            not issued_scopes
            or not issued_scopes.issubset(set(requested_scope.split()))
        ):
            raise McpOAuthExchangeError("oauth_exchange_invalid_response")
    return {"Authorization": f"Bearer {access_token}"}


__all__ = [
    "McpOAuthExchangeError",
    "exchange_on_behalf_of",
    "validate_oauth_endpoint",
]
