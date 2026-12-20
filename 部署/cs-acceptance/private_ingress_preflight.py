"""离线检查客服验收 Windows 回环入口；不启监听器、隧道或网络探针。"""

from __future__ import annotations

import argparse
import ipaddress
import json
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

EXPECTED_ROUTES = {
    "customer": ("customerOrigin", "frontend", "customer"),
    "admin": ("adminOrigin", "frontend-admin", "admin"),
    "agent": ("agentOrigin", "frontend-cs", "agent"),
    "gateway": ("gatewayOrigin", "apisix", "gateway"),
}
EXPECTED_FORWARD_KEYS = {
    "name",
    "hostname",
    "service",
    "localBindAddress",
    "localPort",
    "remoteAddress",
    "remotePort",
}
EXPECTED_TLS_KEYS = {"certificateFile", "intermediatesFile", "trustBundleFile"}
EXPECTED_WSS_PATH = "/ws/cs/agent"


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _dns_hostname(value: Any) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = urlsplit(value)
        port = parsed.port
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or port not in (None, 443)
            or parsed.path not in ("", "/")
            or parsed.query
            or parsed.fragment
        ):
            return None
        hostname = parsed.hostname.lower().rstrip(".")
        if "*" in hostname:
            return None
    except ValueError:
        return None
    try:
        ipaddress.ip_address(hostname)
        return None
    except ValueError:
        pass
    labels = hostname.split(".")
    label_pattern = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
    if len(labels) < 2 or any(not label_pattern.fullmatch(label) for label in labels):
        return None
    return hostname


def _profile_hosts(profile: Any) -> tuple[dict[str, str], list[str]]:
    errors: list[str] = []
    root = _mapping(profile)
    if root.get("schemaVersion") != 2:
        errors.append("profile.schemaVersion")
    domains = _mapping(root.get("domains"))
    hosts: dict[str, str] = {}
    for route_name, (origin_key, _, _) in EXPECTED_ROUTES.items():
        host = _dns_hostname(domains.get(origin_key))
        if host is None:
            errors.append(f"profile.domains.{origin_key}")
        else:
            hosts[route_name] = host
    if len(hosts) == len(EXPECTED_ROUTES) and len(set(hosts.values())) != len(EXPECTED_ROUTES):
        errors.append("profile.domains.uniqueOrigins")

    production_hosts = domains.get("productionHostnames")
    if not isinstance(production_hosts, list) or not production_hosts:
        errors.append("profile.domains.productionHostnames")
    else:
        normalized = [value.lower().rstrip(".") for value in production_hosts if isinstance(value, str)]
        if len(normalized) != len(production_hosts):
            errors.append("profile.domains.productionHostnames")
        for hostname in hosts.values():
            if any(hostname == blocked or hostname.endswith(f".{blocked}") for blocked in normalized):
                errors.append("profile.domains.productionHostnameOverlap")
                break

    ports = _mapping(root.get("ports"))
    profile_port_values: list[int] = []
    for route_name, (_, _, port_key) in EXPECTED_ROUTES.items():
        port = ports.get(port_key)
        if type(port) is not int or not 1024 <= port <= 65535:
            errors.append(f"profile.ports.{port_key}")
        else:
            profile_port_values.append(port)
    if len(profile_port_values) == len(EXPECTED_ROUTES) and len(set(profile_port_values)) != len(EXPECTED_ROUTES):
        errors.append("profile.ports.unique")
    return hosts, errors


def _validate_forward_plan(profile: Any, ingress: Any) -> list[str]:
    hosts, errors = _profile_hosts(profile)
    root = _mapping(ingress)
    if set(root) != {"schemaVersion", "listener", "forwards", "tls", "wssProbe"}:
        errors.append("ingress.fields")
    if root.get("schemaVersion") != 1:
        errors.append("ingress.schemaVersion")

    listener = _mapping(root.get("listener"))
    if set(listener) != {"bindAddress", "port"}:
        errors.append("listener.fields")
    if listener.get("bindAddress") != "127.0.0.1":
        errors.append("listener.loopbackOnly")
    if type(listener.get("port")) is not int or listener.get("port") != 443:
        errors.append("listener.httpsPort")

    forwards = root.get("forwards")
    if not isinstance(forwards, list) or len(forwards) != len(EXPECTED_ROUTES):
        return [*errors, "forwards.exactlyFour"]

    names: set[str] = set()
    local_ports: set[int] = set()
    ports = _mapping(_mapping(profile).get("ports"))
    for entry in forwards:
        route = _mapping(entry)
        name = route.get("name")
        if name not in EXPECTED_ROUTES or name in names:
            errors.append("forwards.names")
            continue
        names.add(name)
        _, service, port_key = EXPECTED_ROUTES[name]
        if set(route) != EXPECTED_FORWARD_KEYS:
            errors.append(f"forwards.{name}.fields")
        if route.get("hostname") != hosts.get(name):
            errors.append(f"forwards.{name}.hostname")
        if route.get("service") != service:
            errors.append(f"forwards.{name}.service")
        if route.get("localBindAddress") != "127.0.0.1":
            errors.append(f"forwards.{name}.localBindAddress")
        if route.get("remoteAddress") != "127.0.0.1":
            errors.append(f"forwards.{name}.remoteAddress")
        local_port = route.get("localPort")
        if type(local_port) is not int or not 1024 <= local_port <= 65535 or local_port == 443:
            errors.append(f"forwards.{name}.localPort")
        elif local_port in local_ports:
            errors.append("forwards.localPortsUnique")
        else:
            local_ports.add(local_port)
        if type(route.get("remotePort")) is not int or route.get("remotePort") != ports.get(port_key):
            errors.append(f"forwards.{name}.remotePort")
    if names != set(EXPECTED_ROUTES):
        errors.append("forwards.names")
    return sorted(set(errors))


def _external_file(value: Any, repo_root: Path) -> Path | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        path = Path(value).expanduser().resolve(strict=True)
        if not path.is_file() or path.is_relative_to(repo_root.resolve()):
            return None
        return path
    except (OSError, RuntimeError, ValueError):
        return None


def _run_openssl(executable: str, arguments: list[str]) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            [executable, *arguments],
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def _verify_tls_bundle(tls: Any, hosts: dict[str, str], repo_root: Path) -> tuple[str, str]:
    config = _mapping(tls)
    if set(config) != EXPECTED_TLS_KEYS:
        return "FAIL", "tls.fields"
    leaf = _external_file(config.get("certificateFile"), repo_root)
    roots = _external_file(config.get("trustBundleFile"), repo_root)
    intermediates_value = config.get("intermediatesFile")
    intermediates = None if intermediates_value in (None, "") else _external_file(intermediates_value, repo_root)
    if leaf is None or roots is None or (intermediates_value not in (None, "") and intermediates is None):
        return "BLOCKED", "tls.certificateOrTrustBundleMissing"
    executable = shutil.which("openssl")
    if executable is None:
        return "BLOCKED", "tls.opensslUnavailable"

    san_result = _run_openssl(executable, ["x509", "-in", str(leaf), "-noout", "-ext", "subjectAltName"])
    if san_result is None or san_result.returncode != 0:
        return "FAIL", "tls.certificateUnreadable"
    _, separator, san_text = san_result.stdout.partition(":")
    if not separator:
        return "FAIL", "tls.subjectAltNameMissing"
    san_entries = re.findall(r"(?:^|,)\s*([A-Za-z][A-Za-z0-9 ]*):", san_text)
    if any(entry.strip().upper() != "DNS" for entry in san_entries):
        return "FAIL", "tls.subjectAltNameMustBeDnsOnly"
    dns_names = re.findall(r"\bDNS:([^,\s]+)", san_text, flags=re.IGNORECASE)
    if (
        len(dns_names) != len(san_entries)
        or any("*" in hostname for hostname in dns_names)
        or sorted(item.lower().rstrip(".") for item in dns_names) != sorted(hosts.values())
    ):
        return "FAIL", "tls.subjectAltNameMismatch"

    for hostname in sorted(hosts.values()):
        arguments = [
            "verify",
            "-purpose",
            "sslserver",
            "-verify_hostname",
            hostname,
            "-CAfile",
            str(roots),
        ]
        if intermediates is not None:
            arguments.extend(["-untrusted", str(intermediates)])
        arguments.append(str(leaf))
        result = _run_openssl(executable, arguments)
        if result is None:
            return "BLOCKED", "tls.verifierUnavailable"
        if result.returncode != 0:
            return "FAIL", "tls.chainOrHostnameVerificationFailed"
    return "PASS", "tls.certificateChainAndFourHostnamesVerifiedOffline"


def _validate_wss_evidence(wss_config: Any, gateway_host: str | None) -> tuple[str, str]:
    config = _mapping(wss_config)
    if set(config) != {"path", "evidence"} or config.get("path") != EXPECTED_WSS_PATH:
        return "FAIL", "wss.pathOrFields"
    evidence = config.get("evidence")
    if evidence is None:
        return "BLOCKED", "wss.liveProbeNotRecorded"
    result = _mapping(evidence)
    required = {
        "schemaVersion",
        "hostname",
        "path",
        "httpStatus",
        "tlsHostnameVerified",
        "trustChainVerified",
        "authenticatedVia",
        "secretMaterialStored",
        "observedAtUtc",
    }
    if set(result) != required:
        return "FAIL", "wss.evidenceFields"
    if (
        result.get("schemaVersion") != 1
        or result.get("hostname") != gateway_host
        or result.get("path") != EXPECTED_WSS_PATH
        or result.get("httpStatus") != 101
        or result.get("tlsHostnameVerified") is not True
        or result.get("trustChainVerified") is not True
        or result.get("authenticatedVia") != "normal-agent-login"
        or result.get("secretMaterialStored") is not False
    ):
        return "FAIL", "wss.probeDidNotMeetAcceptance"
    observed = result.get("observedAtUtc")
    if not isinstance(observed, str):
        return "FAIL", "wss.observedAtUtc"
    try:
        parsed = datetime.fromisoformat(observed.replace("Z", "+00:00"))
    except ValueError:
        return "FAIL", "wss.observedAtUtc"
    if parsed.tzinfo is None or parsed.utcoffset() != timezone.utc.utcoffset(parsed):
        return "FAIL", "wss.observedAtUtc"
    # 结构检查不证明证据真实；离线工具永远不把它记成线上 WSS 通过。
    return "RECORDED_UNVERIFIED", "wss.evidenceShapeOnlyLiveProbeRequired"


def build_report(profile: Any, ingress: Any, repo_root: Path) -> dict[str, Any]:
    hosts, profile_errors = _profile_hosts(profile)
    forwarding_errors = _validate_forward_plan(profile, ingress)
    tls_status, tls_reason = _verify_tls_bundle(_mapping(ingress).get("tls"), hosts, repo_root)
    wss_status, wss_reason = _validate_wss_evidence(_mapping(ingress).get("wssProbe"), hosts.get("gateway"))
    checks = [
        {
            "name": "profile_v2",
            "status": "FAIL" if profile_errors else "PASS",
            "reason": ",".join(sorted(set(profile_errors))) if profile_errors else "four_https_origins_and_ports_read",
        },
        {
            "name": "loopback_ssh_forward_plan",
            "status": "FAIL" if forwarding_errors else "PASS",
            "reason": ",".join(forwarding_errors) if forwarding_errors else "four_services_map_to_loopback_only",
        },
        {"name": "tls_certificate_chain", "status": tls_status, "reason": tls_reason},
        {"name": "wss_live_probe", "status": wss_status, "reason": wss_reason},
    ]
    if any(item["status"] == "FAIL" for item in checks):
        overall = "FAIL"
    elif all(item["status"] == "PASS" for item in checks):
        overall = "PASS"
    else:
        overall = "BLOCKED"
    return {
        "overall": overall,
        "checks": checks,
        "scope": "offline-only; no listener, SSH tunnel, DNS, TLS endpoint, or WSS connection was started",
    }


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description="离线检查客服验收入口配置；不会启动监听器、SSH 或网络探针。")
    parser.add_argument("--profile", default="部署/cs-acceptance/profile.example.json")
    parser.add_argument("--ingress", default="部署/cs-acceptance/windows-ingress.example.json")
    parser.add_argument("--repo", default=".")
    args = parser.parse_args()
    repo_root = Path(args.repo).resolve()
    try:
        profile = _read_json(Path(args.profile))
        ingress = _read_json(Path(args.ingress))
    except (OSError, UnicodeError, json.JSONDecodeError):
        print(json.dumps({"overall": "BLOCKED", "reason": "profile_or_ingress_unreadable"}, ensure_ascii=False))
        return 2
    report = build_report(profile, ingress, repo_root)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return {"PASS": 0, "FAIL": 1, "BLOCKED": 2}[report["overall"]]


if __name__ == "__main__":
    raise SystemExit(main())
