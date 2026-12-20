"""对代理执行无凭据 CONNECT 探针；不启动 API/MCP 或访问业务数据。"""
from __future__ import annotations

import json
import os
import re
import socket
import time
from pathlib import Path
from urllib.parse import urlsplit

ALLOWLIST_FILE = Path("/acceptance/idp-allowlist.txt")
READINESS_FILE = Path("/acceptance/readiness.json")
RESULT_FILE = Path("/evidence/egress-probe-result.json")
DENY_HOST = "mcp-acceptance-deny.invalid"
TIMEOUT_SECONDS = 8
PRE_PROBE_EVIDENCE = (
    "approved_idp_and_client",
    "platform_admin_test_identity",
    "mcp_positive_test_identity",
    "mcp_missing_scope_identity",
    "mcp_other_tenant_identity",
    "idp_egress_allowlist_reviewed",
)
_HOST_PATTERN = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?"
    r"(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)*$"
)


def _allowed_hosts() -> list[str]:
    hosts = []
    for raw in ALLOWLIST_FILE.read_text(encoding="utf-8").splitlines():
        host = raw.strip().lower()
        if not host or host.startswith("#"):
            continue
        if not _HOST_PATTERN.fullmatch(host):
            raise ValueError("IdP 白名单包含非精确主机名")
        hosts.append(host)
    if not hosts or DENY_HOST in hosts:
        raise ValueError("IdP 白名单为空或占用了探针拒绝目标")
    return sorted(set(hosts))


def _verified_idp_hosts() -> set[str]:
    state = json.loads(READINESS_FILE.read_text(encoding="utf-8"))
    fingerprint = os.getenv("MCP_ACCEPTANCE_SOURCE_SHA256", "").strip()
    hosts = set(state.get("approved_idp_hosts") or [])
    evidence = state.get("prestart", {}).get("evidence", {})
    if state.get("schema_version") != 2 or state.get("source_sha256") != fingerprint:
        raise ValueError("候选源码指纹或 readiness 版本不匹配")
    if any(evidence.get(key) is not True for key in PRE_PROBE_EVIDENCE):
        raise ValueError("探针前置身份或出口审核证据未齐")
    return hosts


def _https_host(name: str) -> str:
    parsed = urlsplit(os.getenv(name, "").strip())
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("IdP 地址必须是有效 HTTPS 主机")
    return parsed.hostname.lower()


def _connect_status(
    proxy_host: str,
    proxy_port: int,
    target_host: str,
    target_port: int,
) -> int:
    """只发 CONNECT 请求行；不发送 TLS ClientHello、凭据或业务数据。"""
    with socket.create_connection(
        (proxy_host, proxy_port), timeout=TIMEOUT_SECONDS,
    ) as connection:
        connection.settimeout(TIMEOUT_SECONDS)
        request = (
            f"CONNECT {target_host}:{target_port} HTTP/1.1\r\n"
            f"Host: {target_host}:{target_port}\r\n"
            "Proxy-Connection: close\r\n\r\n"
        )
        connection.sendall(request.encode("ascii"))
        response_line = bytearray()
        while len(response_line) < 512:
            chunk = connection.recv(1)
            if not chunk:
                break
            response_line.extend(chunk)
            if response_line.endswith(b"\r\n"):
                break

    parts = response_line.decode("ascii", errors="replace").split()
    if len(parts) < 2 or not parts[1].isdigit():
        raise ValueError("出口代理返回无法识别的状态行")
    return int(parts[1])


def _connect_status_when_ready(
    proxy_host: str,
    proxy_port: int,
    target_host: str,
    target_port: int,
) -> int:
    last_error: OSError | None = None
    for attempt in range(10):
        try:
            return _connect_status(
                proxy_host, proxy_port, target_host, target_port,
            )
        except OSError as exc:
            last_error = exc
            if attempt < 9:
                time.sleep(0.5)
    if last_error is not None:
        raise last_error
    raise RuntimeError("出口代理不可用")


def run_probe() -> dict:
    fingerprint = os.getenv("MCP_ACCEPTANCE_SOURCE_SHA256", "").strip()
    proxy_host = os.getenv("MCP_ACCEPTANCE_EGRESS_PROXY_HOST", "").strip()
    proxy_port_raw = os.getenv("MCP_ACCEPTANCE_EGRESS_PROXY_PORT", "3128")
    if not fingerprint or not proxy_host:
        raise ValueError("缺少候选指纹或受限代理地址")
    proxy_port = int(proxy_port_raw)
    allowed_hosts = _allowed_hosts()
    if set(allowed_hosts) != _verified_idp_hosts():
        raise ValueError("IdP 主机与已审核白名单不一致")
    idp_hosts = {
        _https_host("MCP_ACCEPTANCE_IDP_ISSUER_URL"),
        _https_host("MCP_ACCEPTANCE_IDP_INTROSPECTION_URL"),
    }
    if not idp_hosts.issubset(set(allowed_hosts)):
        raise ValueError("issuer/introspection 主机未列入白名单")

    checks = {
        "approved_idp_connect": {
            host: _connect_status_when_ready(proxy_host, proxy_port, host, 443)
            for host in allowed_hosts
        },
        "unlisted_https_connect": _connect_status_when_ready(
            proxy_host, proxy_port, DENY_HOST, 443,
        ),
        "plain_http_connect": _connect_status_when_ready(
            proxy_host, proxy_port, allowed_hosts[0], 80,
        ),
    }
    passed = (
        all(status == 200 for status in checks["approved_idp_connect"].values())
        and checks["unlisted_https_connect"] == 403
        and checks["plain_http_connect"] == 403
    )
    return {
        "schema_version": 1,
        "source_sha256": fingerprint,
        "passed": passed,
        "checks": checks,
    }


def main() -> int:
    try:
        report = run_probe()
    except Exception as exc:
        report = {
            "schema_version": 1,
            "source_sha256": os.getenv(
                "MCP_ACCEPTANCE_SOURCE_SHA256", "",
            ).strip(),
            "passed": False,
            "error_type": type(exc).__name__,
            "checks": {},
        }
    RESULT_FILE.parent.mkdir(parents=True, exist_ok=True)
    RESULT_FILE.write_text(
        json.dumps(report, ensure_ascii=True, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print("受限出口探针通过。" if report["passed"] else "受限出口探针未通过。")
    return 0 if report["passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
