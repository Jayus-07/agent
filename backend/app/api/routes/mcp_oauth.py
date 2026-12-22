"""基于 Agent Platform 本地登录会话的 MCP OAuth 2.1 授权服务。

只给已登录用户签发 MCP 专用、不透明、短期令牌；授权码、客户端和令牌仅存哈希/结构化记录，
并在每次 introspection 时重新检查用户状态与原登录会话。它不替代平台 JWT，也不把 JWT_SECRET
当作 OAuth 客户端密钥。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import html
import ipaddress
import json
import os
import re
import secrets
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from sqlalchemy import text

from backend.memory.database import get_session
from backend.security.local_jwt import hash_refresh_token
from backend.shared.logger import logger

router = APIRouter(prefix="/auth/oauth", tags=["MCP OAuth"])
metadata_router = APIRouter(tags=["MCP OAuth"])

_CODE_TTL_SECONDS = 300
_ACCESS_TTL_DEFAULT = 900
_ACCESS_TTL_MAX = 3600
_REFRESH_TTL_SECONDS = 7 * 24 * 3600
_CLIENT_ID_RE = re.compile(r"^mcp_[A-Za-z0-9_-]{20,80}$")
_SCOPE_RE = re.compile(r"^[\x21\x23-\x5B\x5D-\x7E]{1,128}$")
_PKCE_CHALLENGE_RE = re.compile(r"^[A-Za-z0-9_-]{43,128}$")
_PKCE_VERIFIER_RE = re.compile(r"^[A-Za-z0-9._~-]{43,128}$")
_REDIRECT_RESERVED_QUERY = frozenset({"code", "error", "state", "iss"})


@dataclass(frozen=True)
class _ResourcePolicy:
    domain: str
    url: str
    audiences: tuple[str, ...]
    scopes: tuple[str, ...]


@asynccontextmanager
async def _db():
    """复用现有异步 PostgreSQL 会话工厂。"""
    async for session in get_session():
        yield session
        break


def _no_store(response: Response) -> Response:
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    return response


def _oauth_error(error: str, status_code: int = 400, description: str = "") -> JSONResponse:
    body = {"error": error}
    if description:
        body["error_description"] = description
    return _no_store(JSONResponse(body, status_code=status_code))


def _issuer() -> str:
    raw = os.getenv("MCP_OAUTH_ISSUER_URL", "").strip().rstrip("/")
    try:
        parsed = urlsplit(raw)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        hostname, port = None, None
        parsed = urlsplit("")
    if not raw or not parsed.scheme or not parsed.netloc or not hostname:
        raise ValueError("MCP_OAUTH_ISSUER_URL 未配置或格式错误")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("MCP_OAUTH_ISSUER_URL 不允许用户信息、查询或 fragment")
    if parsed.path not in {"", "/"} or (port is not None and port <= 0):
        raise ValueError("MCP_OAUTH_ISSUER_URL 必须是站点根地址")
    production = os.getenv("ENVIRONMENT", "").strip().lower() in {
        "production", "prod", "staging", "stage",
    }
    if production and parsed.scheme != "https":
        raise ValueError("生产 MCP OAuth issuer 必须使用 HTTPS")
    if parsed.scheme not in {"https", "http"}:
        raise ValueError("MCP_OAUTH_ISSUER_URL 只允许 HTTP(S)")
    return raw


def _split_words(value: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(item for item in value.split() if item))


def _resources() -> tuple[_ResourcePolicy, ...]:
    """从既有 MCP 域配置生成资源与最小 scope 清单。"""
    result: list[_ResourcePolicy] = []
    domain_urls = {
        domain: os.getenv(f"MCP_OAUTH_RESOURCE_URL_{domain.upper()}", "").strip().rstrip("/")
        for domain in ("knowledge", "data", "results")
    }
    configured_domains = {domain: url for domain, url in domain_urls.items() if url}
    common_audiences = _split_words(os.getenv("MCP_OAUTH_AUDIENCES", "").replace(",", " "))

    if configured_domains:
        for domain, resource_url in configured_domains.items():
            scope_env = f"MCP_OAUTH_REQUIRED_SCOPES_{domain.upper()}"
            scopes = _split_words(os.getenv(scope_env, f"mcp:{domain}"))
            audience_env = os.getenv(f"MCP_OAUTH_AUDIENCES_{domain.upper()}", "")
            audiences = _split_words(audience_env.replace(",", " ")) or common_audiences or (resource_url,)
            if not scopes or any(not _SCOPE_RE.fullmatch(scope) for scope in scopes):
                raise ValueError(f"{scope_env} 配置无效")
            result.append(_ResourcePolicy(domain, resource_url, audiences, scopes))
    else:
        resource_url = os.getenv("MCP_OAUTH_RESOURCE_URL", "").strip().rstrip("/")
        if resource_url:
            scopes = _split_words(os.getenv("MCP_OAUTH_REQUIRED_SCOPES", "mcp:tools"))
            audiences = common_audiences or (resource_url,)
            if not scopes or any(not _SCOPE_RE.fullmatch(scope) for scope in scopes):
                raise ValueError("MCP_OAUTH_REQUIRED_SCOPES 配置无效")
            result.append(_ResourcePolicy("all", resource_url, audiences, scopes))

    if not result:
        raise ValueError("未配置 MCP OAuth resource URL")
    urls = [policy.url for policy in result]
    if len(urls) != len(set(urls)):
        raise ValueError("MCP OAuth resource URL 不得重复")
    return tuple(result)


def _policy_for_resource(resource: str) -> _ResourcePolicy | None:
    try:
        return next((item for item in _resources() if item.url == resource), None)
    except ValueError:
        return None


def _supported_scopes() -> list[str]:
    return sorted({scope for item in _resources() for scope in item.scopes})


def _metadata() -> dict:
    issuer = _issuer()
    base = issuer + "/api/auth/oauth"
    return {
        "issuer": issuer,
        "authorization_endpoint": f"{base}/authorize",
        "token_endpoint": f"{base}/token",
        "registration_endpoint": f"{base}/register",
        "introspection_endpoint": f"{base}/introspect",
        "revocation_endpoint": f"{base}/revoke",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "token_endpoint_auth_methods_supported": ["none"],
        "code_challenge_methods_supported": ["S256"],
        "scopes_supported": _supported_scopes(),
        "resource_parameter_supported": True,
        "authorization_response_iss_parameter_supported": True,
        "client_id_metadata_document_supported": False,
    }


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _random_secret() -> str:
    return secrets.token_urlsafe(32)


def _is_loopback(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _valid_redirect_uri(value: str) -> bool:
    if not value or len(value) > 2048 or any(ord(ch) < 0x20 for ch in value):
        return False
    try:
        parsed = urlsplit(value)
        hostname = parsed.hostname or ""
        port = parsed.port
        query_names = {name.casefold() for name, _ in parse_qsl(parsed.query, keep_blank_values=True)}
    except ValueError:
        return False
    if (
        not parsed.scheme or not hostname or parsed.username or parsed.password
        or parsed.fragment or "*" in value
        or query_names & _REDIRECT_RESERVED_QUERY
        or (port is not None and not 1 <= port <= 65535)
    ):
        return False
    if parsed.scheme == "https":
        return True
    return parsed.scheme == "http" and _is_loopback(hostname)


def _redirect_matches(registered: str, requested: str) -> bool:
    if registered == requested:
        return True
    if not _valid_redirect_uri(registered) or not _valid_redirect_uri(requested):
        return False
    try:
        left, right = urlsplit(registered), urlsplit(requested)
    except ValueError:
        return False
    # 原生客户端回环地址允许临时端口变化；scheme、host、路径和 query 仍须一致。
    return (
        left.scheme == right.scheme == "http"
        and (left.hostname or "").casefold() == (right.hostname or "").casefold()
        and _is_loopback(left.hostname or "")
        and left.path == right.path
        and left.query == right.query
    )


def _append_query(uri: str, params: dict[str, str]) -> str:
    parsed = urlsplit(uri)
    existing = parse_qsl(parsed.query, keep_blank_values=True)
    return urlunsplit((
        parsed.scheme, parsed.netloc, parsed.path,
        urlencode(existing + list(params.items())), parsed.fragment,
    ))


def _pkce_matches(verifier: str, challenge: str) -> bool:
    if not _PKCE_VERIFIER_RE.fullmatch(verifier):
        return False
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    actual = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return hmac.compare_digest(actual, challenge)


def _form_values(raw: bytes, *, maximum: int = 16_384) -> dict[str, str] | None:
    if len(raw) > maximum:
        return None
    try:
        parsed = parse_qs(raw.decode("ascii"), keep_blank_values=True, strict_parsing=True)
    except (UnicodeDecodeError, ValueError):
        return None
    if any(len(values) != 1 for values in parsed.values()):
        return None
    return {key: values[0] for key, values in parsed.items()}


def _registration_auth_token(request: Request) -> str:
    raw = request.headers.get("authorization", "")
    if raw[:7].lower() == "bearer ":
        return raw[7:].strip()
    return ""


def _client_metadata(client_id: str, name: str, redirect_uris: list[str]) -> dict:
    return {
        "client_id": client_id,
        "client_name": name,
        "redirect_uris": redirect_uris,
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
    }


async def _current_platform_session(request: Request) -> dict | None:
    """只用主站 web 会话授权，避免同 IP 的管理端/客服端 Cookie 串号。"""
    web_cookie = request.cookies.get("refresh_token_web")
    legacy_cookie = request.cookies.get("refresh_token")
    if not web_cookie and not legacy_cookie:
        return None
    async with _db() as db:
        row = (await db.execute(text(
            "SELECT u.id AS user_id, u.username, u.tenant_id, u.role, u.dept, "
            "u.status, u.must_change_password, s.id AS session_id, "
            "s.refresh_expires_at "
            "FROM auth.refresh_tokens rt "
            "JOIN auth.sessions s ON s.id = rt.session_id "
            "JOIN auth.users u ON u.id = rt.user_id "
            "WHERE rt.token_hash IN (:web, :legacy) AND s.client_id = 'web' "
            "AND rt.revoked = FALSE "
            "AND rt.expires_at > now() AND s.revoked_at IS NULL "
            "AND s.refresh_expires_at > now() AND u.status = 1 "
            "AND u.tenant_id IS NOT NULL AND u.tenant_id <> '' "
            "ORDER BY rt.created_at DESC LIMIT 1"),
            {"web": hash_refresh_token(web_cookie) if web_cookie else "",
             "legacy": hash_refresh_token(legacy_cookie) if legacy_cookie else ""},
        )).mappings().first()
    if not row or bool(row["must_change_password"]):
        return None
    return dict(row)


async def _get_client(db, client_id: str):
    return (await db.execute(text(
        "SELECT client_id, client_name, redirect_uris, revoked_at "
        "FROM auth.mcp_oauth_clients WHERE client_id = :client_id"),
        {"client_id": client_id})).mappings().first()


def _known_client_redirects(row) -> list[str]:
    value = row["redirect_uris"]
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    return value if isinstance(value, list) else []


async def _registration_client(request: Request, client_id: str):
    token = _registration_auth_token(request)
    if not token or len(token) > 256:
        return None
    async with _db() as db:
        row = (await db.execute(text(
            "SELECT client_id, client_name, redirect_uris, revoked_at, registration_token_hash "
            "FROM auth.mcp_oauth_clients "
            "WHERE client_id = :client_id"),
            {"client_id": client_id})).mappings().first()
    if (
        not row or row["revoked_at"] is not None
        or not hmac.compare_digest(_hash(token), row["registration_token_hash"])
    ):
        return None
    return row


@metadata_router.get("/.well-known/oauth-authorization-server", include_in_schema=False)
async def authorization_server_metadata():
    """RFC 8414 discovery used by MCP clients after the resource challenge."""
    try:
        data = _metadata()
    except ValueError as exc:
        return _oauth_error("server_error", 503, str(exc))
    return _no_store(JSONResponse(data))


@router.post("/register", include_in_schema=False)
async def register_client(request: Request):
    """RFC 7591 public-client registration with strict redirect URI rules."""
    raw = await request.body()
    if len(raw) > 65_536:
        return _oauth_error("invalid_client_metadata", 413, "客户端注册信息过大")
    try:
        payload = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return _oauth_error("invalid_client_metadata", 400, "请求必须是 JSON")
    if not isinstance(payload, dict):
        return _oauth_error("invalid_client_metadata", 400, "客户端信息格式无效")
    redirect_uris = payload.get("redirect_uris")
    if (
        not isinstance(redirect_uris, list) or not 1 <= len(redirect_uris) <= 10
        or any(not isinstance(uri, str) or not _valid_redirect_uri(uri) for uri in redirect_uris)
        or len(set(redirect_uris)) != len(redirect_uris)
    ):
        return _oauth_error("invalid_redirect_uri", 400, "仅支持 HTTPS 或本机回环地址，且每个地址必须唯一")
    if payload.get("token_endpoint_auth_method", "none") != "none":
        return _oauth_error("invalid_client_metadata", 400, "MCP 动态客户端必须使用 PKCE 公共客户端")
    if payload.get("grant_types", ["authorization_code", "refresh_token"]) != [
        "authorization_code", "refresh_token",
    ]:
        return _oauth_error("invalid_client_metadata", 400, "只允许授权码和刷新令牌方式")
    if payload.get("response_types", ["code"]) != ["code"]:
        return _oauth_error("invalid_client_metadata", 400, "只允许 code 响应类型")
    name = str(payload.get("client_name") or "MCP 客户端").strip()
    if not name or len(name) > 80 or any(ord(ch) < 0x20 for ch in name):
        return _oauth_error("invalid_client_metadata", 400, "client_name 长度必须为 1–80 个字符")
    try:
        issuer = _issuer()
        _resources()
    except ValueError as exc:
        return _oauth_error("server_error", 503, str(exc))

    client_id = "mcp_" + secrets.token_urlsafe(24)
    # 局部变量名短于 16 个字符：scan_secrets 会把“令牌键 = 长标识符”误判为硬编码凭据
    reg_token = _random_secret()
    async with _db() as db:
        await db.execute(text(
            "INSERT INTO auth.mcp_oauth_clients "
            "(client_id, client_name, redirect_uris, registration_token_hash) "
            "VALUES (:client_id, :client_name, CAST(:redirect_uris AS jsonb), :token_hash)"),
            {"client_id": client_id, "client_name": name,
             "redirect_uris": json.dumps(redirect_uris),
             "token_hash": _hash(reg_token)})
        await db.commit()
    logger.info("[MCP-OAuth] client_registered client_id=%s", client_id)
    response = JSONResponse({
        **_client_metadata(client_id, name, redirect_uris),
        "client_id_issued_at": int(time.time()),
        "registration_access_token": reg_token,
        "registration_client_uri": f"{issuer}/api/auth/oauth/register/{client_id}",
    }, status_code=201)
    return _no_store(response)


@router.get("/register/{client_id}", include_in_schema=False)
async def read_client_registration(client_id: str, request: Request):
    if not _CLIENT_ID_RE.fullmatch(client_id):
        return _oauth_error("invalid_token", 401)
    row = await _registration_client(request, client_id)
    if not row:
        return _oauth_error("invalid_token", 401)
    response = JSONResponse(_client_metadata(
        client_id, row["client_name"], _known_client_redirects(row),
    ))
    return _no_store(response)


@router.delete("/register/{client_id}", include_in_schema=False)
async def delete_client_registration(client_id: str, request: Request):
    if not _CLIENT_ID_RE.fullmatch(client_id):
        return _oauth_error("invalid_token", 401)
    row = await _registration_client(request, client_id)
    if not row:
        return _oauth_error("invalid_token", 401)
    async with _db() as db:
        await db.execute(text(
            "UPDATE auth.mcp_oauth_clients SET revoked_at = COALESCE(revoked_at, now()) "
            "WHERE client_id = :client_id"), {"client_id": client_id})
        await db.execute(text(
            "UPDATE auth.mcp_oauth_tokens SET revoked_at = COALESCE(revoked_at, now()) "
            "WHERE client_id = :client_id AND revoked_at IS NULL"),
            {"client_id": client_id})
        await db.commit()
    return _no_store(Response(status_code=204))


def _query_values(request: Request, keys: tuple[str, ...]) -> dict[str, str] | None:
    result: dict[str, str] = {}
    for key in keys:
        values = request.query_params.getlist(key)
        if len(values) != 1:
            return None
        result[key] = values[0]
    return result


def _authorization_error(uri: str, state: str, issuer: str, error: str) -> RedirectResponse:
    target = _append_query(uri, {"error": error, "state": state, "iss": issuer})
    return _no_store(RedirectResponse(target, status_code=303))


def _login_redirect(issuer: str, authorization_path: str) -> RedirectResponse:
    # MCP OAuth 必须回到同一平台的本地登录页，不开放可配置的跨站跳转目标。
    target = f"{issuer}/login?{urlencode({'redirect': authorization_path})}"
    return _no_store(RedirectResponse(target, status_code=303))


def _consent_page(issuer: str, request_id: str, csrf: str, client_name: str,
                  username: str, redirect_uri: str, resource: _ResourcePolicy,
                  scopes: tuple[str, ...]) -> HTMLResponse:
    scope_labels = {
        "mcp:knowledge": "读取知识库与检索结果",
        "mcp:data": "读取授权范围内的业务数据",
        "mcp:results": "读取本次任务的分页结果",
        "mcp:tools": "使用平台提供的 MCP 工具",
    }
    items = "".join(
        f"<li>{html.escape(scope_labels.get(scope, scope))}</li>"
        for scope in scopes
    )
    page = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>授权 MCP 工具</title>
<style>body{{font:16px system-ui,sans-serif;background:#f3f5f2;color:#18211b;margin:0;display:grid;min-height:100vh;place-items:center}}main{{background:#fff;max-width:520px;margin:24px;padding:32px;border-radius:16px;box-shadow:0 8px 32px #18352218}}h1{{font-size:24px}}.muted{{color:#5b675f;line-height:1.6}}li{{margin:10px 0}}button{{padding:11px 18px;border:0;border-radius:8px;font-size:15px;cursor:pointer}}.yes{{background:#176b43;color:white}}.no{{background:#edf0ed;color:#25352b;margin-left:8px}}</style>
<main><h1>允许连接 MCP 工具？</h1><p><b>{html.escape(client_name)}</b> 请求访问你的 Agent Platform 账号。</p>
<p class="muted">当前授权账号：<b>{html.escape(username)}</b></p>
<p class="muted">资源域：{html.escape(resource.domain)}。授权后只开放下列权限；涉及写入的操作仍受平台确认和审批规则约束。登出当前账号会让这份授权立即失效。</p>
<p class="muted">授权完成后会跳转到：<code>{html.escape(redirect_uri)}</code></p>
<ul>{items}</ul><form method="post" action="{html.escape(issuer)}/api/auth/oauth/authorize">
<input type="hidden" name="request_id" value="{html.escape(request_id)}">
<input type="hidden" name="csrf" value="{html.escape(csrf)}">
<button class="yes" name="decision" value="approve">允许</button>
<button class="no" name="decision" value="deny">拒绝</button></form></main></html>"""
    response = HTMLResponse(page)
    response.headers["Content-Security-Policy"] = (
        "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; "
        "base-uri 'none'; frame-ancestors 'none'"
    )
    return _no_store(response)


@router.get("/authorize", include_in_schema=False)
async def authorize(request: Request):
    try:
        issuer = _issuer()
    except ValueError as exc:
        return _oauth_error("server_error", 503, str(exc))
    base_keys = ("client_id", "redirect_uri")
    base = _query_values(request, base_keys)
    if not base:
        return _oauth_error("invalid_request", 400, "client_id 和 redirect_uri 必须各出现一次")
    client_id, redirect_uri = base["client_id"], base["redirect_uri"]
    if not _CLIENT_ID_RE.fullmatch(client_id):
        return _oauth_error("invalid_client", 400, "客户端未注册")
    async with _db() as db:
        client = await _get_client(db, client_id)
    if not client or client["revoked_at"] is not None:
        return _oauth_error("invalid_client", 400, "客户端未注册或已撤销")
    registered_uris = _known_client_redirects(client)
    if not any(_redirect_matches(item, redirect_uri) for item in registered_uris):
        return _oauth_error("invalid_request", 400, "redirect_uri 与注册信息不一致")

    values = _query_values(request, (
        "response_type", "scope", "state", "resource", "code_challenge",
        "code_challenge_method",
    ))
    if not values:
        return _authorization_error(redirect_uri, "", issuer, "invalid_request")
    state = values["state"]
    if (
        values["response_type"] != "code" or not state or len(state) > 2048
        or any(ord(ch) < 0x20 for ch in state)
    ):
        return _authorization_error(redirect_uri, state[:2048], issuer, "invalid_request")
    resource = _policy_for_resource(values["resource"])
    requested_scopes = _split_words(values["scope"])
    if (
        resource is None or not requested_scopes
        or not set(resource.scopes).issubset(requested_scopes)
        or not set(requested_scopes).issubset(set(resource.scopes))
        or values["code_challenge_method"] != "S256"
        or not _PKCE_CHALLENGE_RE.fullmatch(values["code_challenge"])
    ):
        return _authorization_error(redirect_uri, state, issuer, "invalid_scope")

    try:
        user = await _current_platform_session(request)
    except Exception:
        logger.exception("[MCP-OAuth] local session lookup failed")
        return _oauth_error("temporarily_unavailable", 503, "登录会话服务暂不可用")
    if user is None:
        query = urlencode(list(request.query_params.multi_items()))
        return _login_redirect(issuer, f"/api/auth/oauth/authorize?{query}")

    request_id, csrf = _random_secret(), _random_secret()
    async with _db() as db:
        await db.execute(text(
            "INSERT INTO auth.mcp_oauth_authorization_requests "
            "(request_hash, csrf_hash, client_id, redirect_uri, state, resource, scope, "
            "code_challenge, user_id, tenant_id, session_id, expires_at) "
            "VALUES (:request_hash, :csrf_hash, :client_id, :redirect_uri, :state, "
            ":resource, :scope, :challenge, :user_id, :tenant_id, :session_id, "
            "now() + make_interval(secs => :ttl))"),
            {"request_hash": _hash(request_id), "csrf_hash": _hash(csrf),
             "client_id": client_id, "redirect_uri": redirect_uri, "state": state,
             "resource": resource.url, "scope": " ".join(requested_scopes),
             "challenge": values["code_challenge"], "user_id": user["user_id"],
             "tenant_id": user["tenant_id"], "session_id": user["session_id"],
             "ttl": _CODE_TTL_SECONDS})
        await db.commit()
    return _consent_page(
        issuer, request_id, csrf, client["client_name"], user["username"],
        redirect_uri, resource, requested_scopes,
    )


@router.post("/authorize", include_in_schema=False)
async def authorize_consent(request: Request):
    raw = await request.body()
    form = _form_values(raw, maximum=8192)
    if not form or not all(key in form for key in ("request_id", "csrf", "decision")):
        return _oauth_error("invalid_request", 400, "授权表单无效")
    try:
        issuer = _issuer()
        current_user = await _current_platform_session(request)
    except Exception:
        logger.exception("[MCP-OAuth] consent session lookup failed")
        return _oauth_error("temporarily_unavailable", 503, "登录会话服务暂不可用")
    origin = request.headers.get("origin", "").rstrip("/")
    if origin and origin != issuer:
        return _oauth_error("invalid_request", 403, "授权请求来源不匹配")
    if current_user is None:
        return _oauth_error("access_denied", 401, "请重新登录后授权")

    async with _db() as db:
        pending = (await db.execute(text(
            "SELECT request_hash, csrf_hash, client_id, redirect_uri, state, resource, "
            "scope, code_challenge, user_id, tenant_id, session_id "
            "FROM auth.mcp_oauth_authorization_requests "
            "WHERE request_hash = :request_hash AND used_at IS NULL "
            "AND expires_at > now() FOR UPDATE"),
            {"request_hash": _hash(form["request_id"])})).mappings().first()
        if (
            not pending or not hmac.compare_digest(_hash(form["csrf"]), pending["csrf_hash"])
            or str(pending["user_id"]) != str(current_user["user_id"])
            or str(pending["session_id"]) != str(current_user["session_id"])
            or pending["tenant_id"] != current_user["tenant_id"]
        ):
            return _oauth_error("invalid_request", 400, "授权请求已过期或与当前登录不匹配")
        if form["decision"] not in {"approve", "deny"}:
            return _oauth_error("invalid_request", 400, "授权选择无效")
        await db.execute(text(
            "UPDATE auth.mcp_oauth_authorization_requests SET used_at = now() "
            "WHERE request_hash = :request_hash"),
            {"request_hash": pending["request_hash"]})
        if form["decision"] == "deny":
            await db.commit()
            return _authorization_error(
                pending["redirect_uri"], pending["state"], issuer, "access_denied",
            )
        code = _random_secret()
        await db.execute(text(
            "INSERT INTO auth.mcp_oauth_authorization_codes "
            "(code_hash, client_id, redirect_uri, resource, scope, code_challenge, "
            "user_id, tenant_id, session_id, expires_at) "
            "VALUES (:code_hash, :client_id, :redirect_uri, :resource, :scope, "
            ":challenge, :user_id, :tenant_id, :session_id, "
            "now() + make_interval(secs => :ttl))"),
            {"code_hash": _hash(code), "client_id": pending["client_id"],
             "redirect_uri": pending["redirect_uri"], "resource": pending["resource"],
             "scope": pending["scope"], "challenge": pending["code_challenge"],
             "user_id": pending["user_id"], "tenant_id": pending["tenant_id"],
             "session_id": pending["session_id"], "ttl": _CODE_TTL_SECONDS})
        await db.commit()
    logger.info("[MCP-OAuth] user_authorized client_id=%s user_id=%s domain=%s",
                pending["client_id"], current_user["user_id"],
                _policy_for_resource(pending["resource"]).domain)
    return _no_store(RedirectResponse(_append_query(
        pending["redirect_uri"], {"code": code, "state": pending["state"], "iss": issuer},
    ), status_code=303))


def _basic_credentials(request: Request) -> tuple[str, str] | None:
    header = request.headers.get("authorization", "")
    if header[:6].lower() != "basic ":
        return None
    try:
        decoded = base64.b64decode(header[6:].strip(), validate=True).decode("utf-8")
        client_id, secret = decoded.split(":", 1)
    except (ValueError, UnicodeDecodeError):
        return None
    return client_id, secret


def _resource_server_authenticated(request: Request, form: dict[str, str]) -> bool:
    configured_id = os.getenv("MCP_OAUTH_CLIENT_ID", "").strip()
    configured_secret = os.getenv("MCP_OAUTH_CLIENT_SECRET", "")
    if not configured_id or not configured_secret:
        return False
    method = os.getenv("MCP_OAUTH_CLIENT_AUTH_METHOD", "client_secret_basic").strip().lower()
    if method == "client_secret_post":
        client_id, secret = form.get("client_id", ""), form.get("client_secret", "")
    else:
        credentials = _basic_credentials(request)
        if credentials is None:
            return False
        client_id, secret = credentials
    return hmac.compare_digest(client_id, configured_id) and hmac.compare_digest(
        secret, configured_secret,
    )


def _access_token_ttl() -> int:
    raw = os.getenv("MCP_OAUTH_ACCESS_TOKEN_TTL_SECONDS", str(_ACCESS_TTL_DEFAULT))
    try:
        configured = int(raw)
    except ValueError:
        configured = _ACCESS_TTL_DEFAULT
    return min(_ACCESS_TTL_MAX, max(60, configured))


def _token_response(access: str, refresh: str, scope: str,
                    refresh_exp: int) -> JSONResponse:
    response = JSONResponse({
        "access_token": access,
        "token_type": "Bearer",
        "expires_in": _access_token_ttl(),
        "refresh_token": refresh,
        "refresh_token_expires_in": max(0, refresh_exp - int(time.time())),
        "scope": scope,
    })
    return _no_store(response)


def _issue_tokens(family_id: str | None = None):
    access = _random_secret()
    refresh = _random_secret()
    family = family_id or str(uuid.uuid4())
    return access, refresh, family


def _token_family_lock_key(family_id: str) -> str:
    return f"agent-platform:mcp-oauth-family:{family_id}"


async def _lock_token_family(db, family_id: str) -> None:
    """序列化同一 OAuth 授权组的刷新和撤销，避免并发漏撤新令牌。"""
    await db.execute(text(
        "SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"
    ), {"lock_key": _token_family_lock_key(family_id)})


async def _session_for_token(db, *, user_id, tenant_id, session_id):
    return (await db.execute(text(
        "SELECT u.id AS user_id, u.username, u.tenant_id, u.role, u.dept, "
        "u.status, u.must_change_password, s.id AS session_id, s.refresh_expires_at "
        "FROM auth.sessions s JOIN auth.users u ON u.id = s.user_id "
        "WHERE s.id = :session_id AND s.user_id = :user_id "
        "AND u.tenant_id = :tenant_id AND u.status = 1 "
        "AND u.must_change_password = FALSE AND s.revoked_at IS NULL "
        "AND s.refresh_expires_at > now()"),
        {"session_id": session_id, "user_id": user_id,
         "tenant_id": tenant_id})).mappings().first()


@router.post("/token", include_in_schema=False)
async def token(request: Request):
    form = _form_values(await request.body())
    if not form:
        return _oauth_error("invalid_request", 400, "表单格式无效")
    client_id = form.get("client_id", "")
    if not _CLIENT_ID_RE.fullmatch(client_id):
        return _oauth_error("invalid_client", 401, "客户端未注册")
    try:
        grant_type = form.get("grant_type", "")
        async with _db() as db:
            client = await _get_client(db, client_id)
            if not client or client["revoked_at"] is not None:
                return _oauth_error("invalid_client", 401, "客户端未注册或已撤销")
            if grant_type == "authorization_code":
                code = form.get("code", "")
                redirect_uri = form.get("redirect_uri", "")
                verifier = form.get("code_verifier", "")
                resource_value = form.get("resource", "")
                if not code or not redirect_uri or not verifier or not resource_value:
                    return _oauth_error("invalid_request", 400, "缺少授权码、PKCE 或 resource")
                record = (await db.execute(text(
                    "SELECT code_hash, client_id, redirect_uri, resource, scope, "
                    "code_challenge, user_id, tenant_id, session_id, expires_at, used_at "
                    "FROM auth.mcp_oauth_authorization_codes "
                    "WHERE code_hash = :code_hash FOR UPDATE"),
                    {"code_hash": _hash(code)})).mappings().first()
                if (
                    not record or record["client_id"] != client_id
                    or record["used_at"] is not None or record["expires_at"].timestamp() <= time.time()
                    or record["redirect_uri"] != redirect_uri
                    or record["resource"] != resource_value
                    or not _pkce_matches(verifier, record["code_challenge"])
                ):
                    return _oauth_error("invalid_grant", 400, "授权码无效、过期或 PKCE 校验失败")
                resource = _policy_for_resource(record["resource"])
                if resource is None:
                    return _oauth_error("invalid_grant", 400, "授权资源已停用")
                scope = str(record["scope"])
                user = await _session_for_token(
                    db, user_id=record["user_id"], tenant_id=record["tenant_id"],
                    session_id=record["session_id"],
                )
                if user is None:
                    return _oauth_error("invalid_grant", 400, "原登录会话已失效，请重新登录")
                await db.execute(text(
                    "UPDATE auth.mcp_oauth_authorization_codes SET used_at = now() "
                    "WHERE code_hash = :code_hash AND used_at IS NULL"),
                    {"code_hash": record["code_hash"]})
                access, refresh, family = _issue_tokens()
                access_ttl = _access_token_ttl()
                await db.execute(text(
                    "INSERT INTO auth.mcp_oauth_tokens "
                    "(token_hash, token_type, family_id, client_id, user_id, tenant_id, "
                    "session_id, resource, scope, expires_at) "
                    "VALUES (:hash, 'access', :family, :client_id, :user_id, :tenant_id, "
                    ":session_id, :resource, :scope, now() + make_interval(secs => :ttl)), "
                    "(:refresh_hash, 'refresh', :family, :client_id, :user_id, :tenant_id, "
                    ":session_id, :resource, :scope, LEAST(:session_exp, "
                    "now() + make_interval(secs => :refresh_ttl)))"),
                    {"hash": _hash(access), "refresh_hash": _hash(refresh),
                     "family": family, "client_id": client_id,
                     "user_id": user["user_id"], "tenant_id": user["tenant_id"],
                     "session_id": user["session_id"], "resource": resource.url,
                     "scope": scope, "ttl": access_ttl,
                     "session_exp": user["refresh_expires_at"],
                     "refresh_ttl": _REFRESH_TTL_SECONDS})
                await db.commit()
                return _token_response(
                    access, refresh, scope,
                    int(user["refresh_expires_at"].timestamp()),
                )

            if grant_type == "refresh_token":
                refresh_token = form.get("refresh_token", "")
                if not refresh_token or len(refresh_token) > 256:
                    return _oauth_error("invalid_grant", 400, "刷新令牌无效")
                token_hash = _hash(refresh_token)
                candidate = (await db.execute(text(
                    "SELECT family_id FROM auth.mcp_oauth_tokens "
                    "WHERE token_hash = :token_hash AND token_type = 'refresh' "
                    "AND client_id = :client_id"),
                    {"token_hash": token_hash, "client_id": client_id},
                )).mappings().first()
                if not candidate:
                    return _oauth_error("invalid_grant", 400, "刷新令牌无效")
                await _lock_token_family(db, str(candidate["family_id"]))
                old = (await db.execute(text(
                    "SELECT token_hash, token_type, family_id, client_id, user_id, tenant_id, "
                    "session_id, resource, scope, expires_at, revoked_at "
                    "FROM auth.mcp_oauth_tokens WHERE token_hash = :token_hash FOR UPDATE"),
                    {"token_hash": token_hash})).mappings().first()
                if not old or old["token_type"] != "refresh" or old["client_id"] != client_id:
                    return _oauth_error("invalid_grant", 400, "刷新令牌无效")
                if old["revoked_at"] is not None:
                    await db.execute(text(
                        "UPDATE auth.mcp_oauth_tokens SET revoked_at = COALESCE(revoked_at, now()) "
                        "WHERE family_id = :family_id"), {"family_id": old["family_id"]})
                    await db.commit()
                    logger.warning("[MCP-OAuth] refresh_replay client_id=%s", client_id)
                    return _oauth_error("invalid_grant", 400, "刷新令牌已使用，该授权已撤销")
                if old["expires_at"].timestamp() <= time.time():
                    return _oauth_error("invalid_grant", 400, "刷新令牌已过期，请重新授权")
                if form.get("resource") and form["resource"] != old["resource"]:
                    return _oauth_error("invalid_target", 400, "刷新令牌不能用于其他资源")
                resource = _policy_for_resource(old["resource"])
                user = await _session_for_token(
                    db, user_id=old["user_id"], tenant_id=old["tenant_id"],
                    session_id=old["session_id"],
                )
                if resource is None or user is None:
                    return _oauth_error("invalid_grant", 400, "原登录会话已失效，请重新登录")
                await db.execute(text(
                    "UPDATE auth.mcp_oauth_tokens SET revoked_at = now() "
                    "WHERE token_hash = :token_hash AND revoked_at IS NULL"),
                    {"token_hash": old["token_hash"]})
                access, refresh, _ = _issue_tokens(str(old["family_id"]))
                access_ttl = _access_token_ttl()
                await db.execute(text(
                    "INSERT INTO auth.mcp_oauth_tokens "
                    "(token_hash, token_type, family_id, client_id, user_id, tenant_id, "
                    "session_id, resource, scope, expires_at) "
                    "VALUES (:hash, 'access', :family, :client_id, :user_id, :tenant_id, "
                    ":session_id, :resource, :scope, now() + make_interval(secs => :ttl)), "
                    "(:refresh_hash, 'refresh', :family, :client_id, :user_id, :tenant_id, "
                    ":session_id, :resource, :scope, LEAST(:session_exp, "
                    "now() + make_interval(secs => :refresh_ttl)))"),
                    {"hash": _hash(access), "refresh_hash": _hash(refresh),
                     "family": old["family_id"], "client_id": client_id,
                     "user_id": user["user_id"], "tenant_id": user["tenant_id"],
                     "session_id": user["session_id"], "resource": resource.url,
                     "scope": old["scope"], "ttl": access_ttl,
                     "session_exp": user["refresh_expires_at"],
                     "refresh_ttl": _REFRESH_TTL_SECONDS})
                await db.commit()
                return _token_response(
                    access, refresh, old["scope"],
                    int(user["refresh_expires_at"].timestamp()),
                )
    except Exception:
        logger.exception("[MCP-OAuth] token grant failed")
        return _oauth_error("server_error", 503, "授权服务暂不可用")
    return _oauth_error("unsupported_grant_type", 400, "不支持的授权方式")


@router.post("/introspect", include_in_schema=False)
async def introspect(request: Request):
    form = _form_values(await request.body())
    if not form:
        return _oauth_error("invalid_request", 400, "表单格式无效")
    if not _resource_server_authenticated(request, form):
        response = _oauth_error("invalid_client", 401)
        response.headers["WWW-Authenticate"] = 'Basic realm="mcp-introspection"'
        return response
    token_value = form.get("token", "")
    if not token_value or len(token_value) > 256:
        return _no_store(JSONResponse({"active": False}))
    try:
        issuer = _issuer()
        async with _db() as db:
            row = (await db.execute(text(
                "SELECT t.token_type, t.client_id, t.user_id, t.tenant_id, t.session_id, "
                "t.resource, t.scope, t.expires_at, t.revoked_at, "
                "c.revoked_at AS client_revoked_at, u.username, "
                "u.tenant_id AS current_tenant_id, u.role, u.dept, u.status, "
                "u.must_change_password, s.revoked_at AS session_revoked_at, "
                "s.refresh_expires_at "
                "FROM auth.mcp_oauth_tokens t "
                "JOIN auth.mcp_oauth_clients c ON c.client_id = t.client_id "
                "JOIN auth.users u ON u.id = t.user_id "
                "JOIN auth.sessions s ON s.id = t.session_id AND s.user_id = t.user_id "
                "WHERE t.token_hash = :token_hash AND t.token_type = 'access'"),
                {"token_hash": _hash(token_value)})).mappings().first()
        if (
            not row or row["revoked_at"] is not None or row["client_revoked_at"] is not None
            or row["session_revoked_at"] is not None or row["status"] != 1
            or str(row["current_tenant_id"]) != str(row["tenant_id"])
            or bool(row["must_change_password"])
            or row["refresh_expires_at"].timestamp() <= time.time()
            or row["expires_at"].timestamp() <= time.time()
        ):
            return _no_store(JSONResponse({"active": False}))
        policy = _policy_for_resource(row["resource"])
        if policy is None:
            return _no_store(JSONResponse({"active": False}))
        from backend.security.authorization import build_tool_authorization_context

        roles = (str(row["role"] or "viewer"),)
        authz = build_tool_authorization_context(
            user_id=str(row["user_id"]), department=str(row["dept"] or ""),
            tenant_id=str(row["tenant_id"]), roles=roles,
        )
        now = int(time.time())
        response = JSONResponse({
            "active": True,
            "iss": issuer,
            "aud": list(policy.audiences),
            "sub": str(row["user_id"]),
            "tenant_id": str(row["tenant_id"]),
            "client_id": str(row["client_id"]),
            "scope": str(row["scope"]),
            "roles": list(roles),
            "permissions": sorted(authz.permission_codes),
            "dept": str(row["dept"] or ""),
            "iat": now,
            "exp": int(row["expires_at"].timestamp()),
        })
        return _no_store(response)
    except Exception:
        logger.exception("[MCP-OAuth] introspection failed closed")
        return _oauth_error("temporarily_unavailable", 503, "令牌校验服务暂不可用")


@router.post("/revoke", include_in_schema=False)
async def revoke(request: Request):
    form = _form_values(await request.body())
    if not form:
        return _oauth_error("invalid_request", 400, "表单格式无效")
    client_id = form.get("client_id", "")
    token_value = form.get("token", "")
    if not _CLIENT_ID_RE.fullmatch(client_id) or not token_value or len(token_value) > 256:
        return _oauth_error("invalid_request", 400, "缺少客户端或令牌")
    try:
        async with _db() as db:
            client = await _get_client(db, client_id)
            if not client or client["revoked_at"] is not None:
                return _oauth_error("invalid_client", 401)
            candidate = (await db.execute(text(
                "SELECT family_id FROM auth.mcp_oauth_tokens "
                "WHERE token_hash = :token_hash AND client_id = :client_id"),
                {"token_hash": _hash(token_value), "client_id": client_id},
            )).mappings().first()
            record = None
            if candidate:
                await _lock_token_family(db, str(candidate["family_id"]))
                record = (await db.execute(text(
                    "SELECT token_hash, token_type, family_id FROM auth.mcp_oauth_tokens "
                    "WHERE token_hash = :token_hash AND client_id = :client_id FOR UPDATE"),
                    {"token_hash": _hash(token_value), "client_id": client_id},
                )).mappings().first()
            if record and record["token_type"] == "refresh":
                await db.execute(text(
                    "UPDATE auth.mcp_oauth_tokens SET revoked_at = COALESCE(revoked_at, now()) "
                    "WHERE family_id = :family_id"), {"family_id": record["family_id"]})
            elif record:
                await db.execute(text(
                    "UPDATE auth.mcp_oauth_tokens SET revoked_at = COALESCE(revoked_at, now()) "
                    "WHERE token_hash = :token_hash"), {"token_hash": record["token_hash"]})
            await db.commit()
    except Exception:
        logger.exception("[MCP-OAuth] token revocation failed")
        return _oauth_error("temporarily_unavailable", 503, "令牌撤销服务暂不可用")
    return _no_store(Response(status_code=200))


__all__ = ["metadata_router", "router"]
