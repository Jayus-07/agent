"""在生产部署前检查必须的环境配置，不打印任何密钥内容。"""
from __future__ import annotations

import base64
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

from dotenv import dotenv_values


def validate_production_env(path: Path) -> list[str]:
    """检查生产预算、密钥和 MCP OAuth 配置，不返回敏感值。"""
    if not path.is_file():
        return ["production environment file is missing"]

    values = dotenv_values(path)
    errors: list[str] = []
    budget_mode = (values.get("LLM_BUDGET_MODE") or "").strip().lower()
    if budget_mode not in {"off", "observe", "enforce"}:
        errors.append(
            "LLM_BUDGET_MODE must be explicitly set to off, observe, or enforce"
        )

    encryption_key = (values.get("SECRETS_ENCRYPTION_KEY") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{43}=", encryption_key):
        errors.append(
            "SECRETS_ENCRYPTION_KEY must be a valid Fernet key; restore the original key"
        )
    else:
        try:
            decoded = base64.urlsafe_b64decode(encryption_key.encode("ascii"))
        except (ValueError, UnicodeEncodeError):
            errors.append("SECRETS_ENCRYPTION_KEY must be a valid Fernet key")
        else:
            if len(decoded) != 32:
                errors.append("SECRETS_ENCRYPTION_KEY must be a valid Fernet key")

    environment = (values.get("ENVIRONMENT") or "").strip().lower()
    if environment not in {"production", "prod"}:
        errors.append("ENVIRONMENT must be production for the production release")

    auth_mode = (values.get("MCP_PROTOCOL_AUTH_MODE") or "").strip().lower()
    if auth_mode != "oauth":
        errors.append("MCP_PROTOCOL_AUTH_MODE must be oauth in production")

    approval_mode = (values.get("TOOL_APPROVAL_MODE") or "").strip().lower()
    if approval_mode != "required":
        errors.append("TOOL_APPROVAL_MODE must be required in production")

    active_profiles = {
        value.strip()
        for value in (values.get("COMPOSE_PROFILES") or "").split(",")
        if value.strip()
    }
    domain_profile_enabled = "mcp-domains" in active_profiles
    if not domain_profile_enabled:
        errors.append(
            "COMPOSE_PROFILES must include mcp-domains for the production MCP cluster"
        )

    required_mcp_values = [
        "MCP_OAUTH_ISSUER_URL",
        "MCP_OAUTH_INTROSPECTION_URL",
        "MCP_OAUTH_CLIENT_ID",
        "MCP_OAUTH_CLIENT_SECRET",
    ]
    for name in required_mcp_values:
        if not (values.get(name) or "").strip():
            errors.append(f"{name} must be configured for production MCP OAuth")

    def is_production_https_url(value: str) -> bool:
        try:
            parsed = urlparse(value.strip())
            hostname = parsed.hostname
            port = parsed.port
        except ValueError:
            return False
        return bool(
            parsed.scheme.lower() == "https"
            and parsed.netloc
            and hostname
            and (port is None or port > 0)
            and not parsed.username
            and not parsed.password
            and not parsed.params
            and not parsed.query
            and not parsed.fragment
        )

    oauth_url_names = ["MCP_OAUTH_ISSUER_URL", "MCP_OAUTH_INTROSPECTION_URL"]
    for name in oauth_url_names:
        value = (values.get(name) or "").strip()
        if value and not is_production_https_url(value):
            errors.append(f"{name} must be a valid HTTPS URL without query or credentials")

    egress_allowlist = tuple(
        value.strip()
        for value in (values.get("MCP_EGRESS_ALLOWLIST") or "").split(",")
        if value.strip()
    )
    if not egress_allowlist:
        errors.append("MCP_EGRESS_ALLOWLIST must contain approved hosts in production")
    elif any("*" in pattern for pattern in egress_allowlist):
        errors.append(
            "MCP_EGRESS_ALLOWLIST must use exact hosts in production; "
            "wildcards are not allowed"
        )

    for domain in ("KNOWLEDGE", "DATA", "RESULTS"):
        scope_name = f"MCP_OAUTH_REQUIRED_SCOPES_{domain}"
        if scope_name in values:
            configured_scopes = (values.get(scope_name) or "").split()
            if any(scope.casefold() == "mcp:tools" for scope in configured_scopes):
                errors.append(f"{scope_name} must not contain the broad mcp:tools scope")
            foreign_prefixes = tuple(
                f"mcp:{other.lower()}"
                for other in ("KNOWLEDGE", "DATA", "RESULTS")
                if other != domain
            )
            if any(
                scope.casefold() == prefix
                or scope.casefold().startswith(f"{prefix}:")
                for scope in configured_scopes
                for prefix in foreign_prefixes
            ):
                errors.append(
                    f"{scope_name} must not contain scopes for other MCP domains"
                )

        name = f"MCP_OAUTH_RESOURCE_URL_{domain}"
        value = (values.get(name) or "").strip()
        if not value:
            errors.append(f"{name} must be configured for the production MCP cluster")
            continue
        if not is_production_https_url(value):
            errors.append(f"{name} must be a valid HTTPS URL without query or credentials")
            continue
        expected_path = f"/mcp/domains/{domain.lower()}"
        if urlparse(value).path.rstrip("/") != expected_path:
            errors.append(f"{name} path must be {expected_path}")

    return errors


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: validate_production_env.py <env-file>", file=sys.stderr)
        return 2

    errors = validate_production_env(Path(sys.argv[1]))
    if errors:
        for error in errors:
            print(f"[production preflight] {error}", file=sys.stderr)
        return 1

    print("[production preflight] required settings are valid")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
