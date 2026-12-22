"""离线覆盖分阶段 MCP 验收门禁。"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from local_idp_config import (
    LOCAL_IDP_AUDIENCES,
    LOCAL_IDP_INTERNAL_DISCOVERY_URL,
    LOCAL_IDP_INTROSPECTION_URL,
    LOCAL_IDP_ISSUER_URL,
    LOCAL_IDP_PUBLIC_INTROSPECTION_URL,
    LOCAL_INSPECTOR_CLIENT_ID,
    LOCAL_INSPECTOR_REDIRECT_URI,
    LOCAL_INTROSPECTION_CLIENT_ID,
    LOCAL_MCP_RESOURCE_URL,
    LOCAL_TENANT_ID,
    render_local_apisix,
    validate_local_apisix,
    validate_local_idp_urls,
    validate_local_realm,
    validate_local_tls_artifacts,
    validate_local_tls_sans,
    validate_local_user_import,
)
from preflight import (
    COMPLETION_EVIDENCE,
    LOCAL_COMPLETION_EVIDENCE,
    PRE_PROBE_EVIDENCE,
    ROOT,
    evaluate_completion_gate,
    evaluate_local_completion_gate,
    evaluate_local_idp_ready_gate,
    evaluate_local_profile_gate,
    evaluate_probe_gate,
    evaluate_startup_gate,
)

FINGERPRINT = "candidate-sha256"
ALLOWED_HOSTS = {"idp.acceptance.example"}


def _state() -> dict:
    report = {
        "schema_version": 1,
        "source_sha256": FINGERPRINT,
        "passed": True,
        "checks": {
            "approved_idp_connect": {
                "idp.acceptance.example": 200,
            },
            "unlisted_https_connect": 403,
            "plain_http_connect": 403,
        },
    }
    report_bytes = (json.dumps(report, sort_keys=True) + "\n").encode()
    return {
        "schema_version": 2,
        "source_sha256": FINGERPRINT,
        "approved_idp_hosts": sorted(ALLOWED_HOSTS),
        "prestart": {
            "evidence": {key: True for key in PRE_PROBE_EVIDENCE},
            "egress_probe": {
                "passed": True,
                "source_sha256": FINGERPRINT,
                "result_sha256": hashlib.sha256(report_bytes).hexdigest(),
            },
        },
        "acceptance": {
            "complete": False,
            "source_sha256": "",
            "evidence": {key: False for key in COMPLETION_EVIDENCE},
        },
        "local_idp": {
            "enabled": True,
            "source_sha256": FINGERPRINT,
            "issuer_url": LOCAL_IDP_ISSUER_URL,
            "tenant_id": LOCAL_TENANT_ID,
            "runtime_acceptance": {
                "complete": False,
                "source_sha256": "",
                "evidence": {
                    key: False for key in LOCAL_COMPLETION_EVIDENCE
                },
            },
        },
        "_report_bytes": report_bytes,
    }


def _write_report(state: dict, path: Path) -> None:
    path.write_bytes(state.pop("_report_bytes"))


def test_probe_gate_rejects_missing_environment_evidence() -> None:
    state = _state()
    state["prestart"]["evidence"]["approved_idp_and_client"] = False

    blockers = evaluate_probe_gate(
        state,
        FINGERPRINT,
        ALLOWED_HOSTS,
        "idp.acceptance.example",
        "idp.acceptance.example",
    )

    assert "启动前证据未确认：approved_idp_and_client" in blockers


def test_startup_gate_passes_before_trace_completion_evidence(
    tmp_path: Path,
) -> None:
    state = _state()
    report_path = tmp_path / "egress-probe-result.json"
    _write_report(state, report_path)

    blockers = evaluate_startup_gate(
        state,
        FINGERPRINT,
        ALLOWED_HOSTS,
        "idp.acceptance.example",
        "idp.acceptance.example",
        report_path,
    )

    assert blockers == []
    assert state["acceptance"]["complete"] is False
    assert all(
        state["acceptance"]["evidence"][key] is False
        for key in COMPLETION_EVIDENCE
    )


def test_completion_gate_fails_until_trace_and_runtime_evidence_exist(
    tmp_path: Path,
) -> None:
    state = _state()
    report_path = tmp_path / "egress-probe-result.json"
    _write_report(state, report_path)

    blockers = evaluate_completion_gate(
        state,
        FINGERPRINT,
        ALLOWED_HOSTS,
        "idp.acceptance.example",
        "idp.acceptance.example",
        report_path,
    )

    assert "真实隔离验收尚未标记完成" in blockers
    assert "验收完成证据未确认：model_vendor_egress_blocked" in blockers
    assert "验收完成证据未确认：trace_persisted_and_read_back" in blockers
    assert "验收完成证据未确认：admin_trace_same_id" in blockers


def test_startup_gate_rejects_missing_restricted_egress_probe(
    tmp_path: Path,
) -> None:
    state = _state()
    state["prestart"]["egress_probe"]["passed"] = False
    report_path = tmp_path / "egress-probe-result.json"
    _write_report(state, report_path)

    blockers = evaluate_startup_gate(
        state,
        FINGERPRINT,
        ALLOWED_HOSTS,
        "idp.acceptance.example",
        "idp.acceptance.example",
        report_path,
    )

    assert "受限 IdP 出站探针尚未通过人工核对" in blockers


def test_local_idp_profile_matches_mcp_contract_without_production_idp() -> None:
    state = _state()
    realm = json.loads(
        (
            Path(__file__).parent
            / "keycloak"
            / "mcp-acceptance-realm.json"
        ).read_text(encoding="utf-8")
    )
    base_apisix = (ROOT / "apisix" / "apisix.yaml").read_text(
        encoding="utf-8",
    )
    rendered_apisix = render_local_apisix(base_apisix)

    blockers = evaluate_local_profile_gate(
        state,
        FINGERPRINT,
        LOCAL_IDP_ISSUER_URL,
        realm,
        base_apisix,
        rendered_apisix,
        LOCAL_IDP_INTROSPECTION_URL,
        LOCAL_MCP_RESOURCE_URL,
        LOCAL_IDP_AUDIENCES,
        LOCAL_INTROSPECTION_CLIENT_ID,
    )

    assert blockers == []
    assert validate_local_apisix(base_apisix, rendered_apisix) == []


def test_local_idp_profile_rejects_external_issuer_and_wrong_tenant() -> None:
    state = _state()
    state["local_idp"]["issuer_url"] = "https://idp.example.com/realm"
    state["local_idp"]["tenant_id"] = "default"
    realm = json.loads(
        (
            Path(__file__).parent
            / "keycloak"
            / "mcp-acceptance-realm.json"
        ).read_text(encoding="utf-8")
    )
    base_apisix = (ROOT / "apisix" / "apisix.yaml").read_text(
        encoding="utf-8",
    )

    blockers = evaluate_local_profile_gate(
        state,
        FINGERPRINT,
        "https://idp.example.com/realm",
        realm,
        base_apisix,
        render_local_apisix(base_apisix),
    )

    assert any("固定的本机 HTTPS 回环地址" in blocker for blocker in blockers)
    assert any("专用合成租户" in blocker for blocker in blockers)


def test_local_idp_profile_rejects_external_runtime_oauth_targets() -> None:
    state = _state()
    realm = json.loads(
        (
            Path(__file__).parent
            / "keycloak"
            / "mcp-acceptance-realm.json"
        ).read_text(encoding="utf-8")
    )
    base_apisix = (ROOT / "apisix" / "apisix.yaml").read_text(
        encoding="utf-8",
    )

    blockers = evaluate_local_profile_gate(
        state,
        FINGERPRINT,
        LOCAL_IDP_ISSUER_URL,
        realm,
        base_apisix,
        render_local_apisix(base_apisix),
        "https://production-idp.example.com/introspect",
        LOCAL_MCP_RESOURCE_URL,
        LOCAL_IDP_AUDIENCES,
        LOCAL_INTROSPECTION_CLIENT_ID,
    )

    assert "MCP introspection 必须走 HTTPS Compose 内部服务 local-idp:18543" in blockers

    blockers = evaluate_local_profile_gate(
        state,
        FINGERPRINT,
        LOCAL_IDP_ISSUER_URL,
        realm,
        base_apisix,
        render_local_apisix(base_apisix),
        LOCAL_IDP_INTROSPECTION_URL,
        "https://production-mcp.example.com/resource",
        LOCAL_IDP_AUDIENCES,
        LOCAL_INTROSPECTION_CLIENT_ID,
    )

    assert "本机 MCP 资源地址只能使用隔离知识域 MCP 地址" in blockers

    blockers = evaluate_local_profile_gate(
        state,
        FINGERPRINT,
        LOCAL_IDP_ISSUER_URL,
        realm,
        base_apisix,
        render_local_apisix(base_apisix),
        LOCAL_IDP_INTROSPECTION_URL,
        LOCAL_MCP_RESOURCE_URL,
        "production-resource-audience",
        LOCAL_INTROSPECTION_CLIENT_ID,
    )

    assert "本机 MCP audience 必须与隔离 IdP 客户端和资源地址一致" in blockers

    blockers = evaluate_local_profile_gate(
        state,
        FINGERPRINT,
        LOCAL_IDP_ISSUER_URL,
        realm,
        base_apisix,
        render_local_apisix(base_apisix),
        LOCAL_IDP_INTROSPECTION_URL,
        LOCAL_MCP_RESOURCE_URL,
        LOCAL_IDP_AUDIENCES,
        "production-introspection-client",
    )

    assert "本机 introspection 客户端必须使用专用隔离客户端" in blockers

    blockers = evaluate_local_profile_gate(
        state,
        FINGERPRINT,
        LOCAL_IDP_ISSUER_URL,
        realm,
        base_apisix,
        render_local_apisix(base_apisix),
        discovery_url="https://external.example/.well-known/openid-configuration",
    )
    assert "IdP discovery 必须走 HTTPS Compose 内部服务 local-idp:18543" in blockers


def test_local_idp_discovery_requires_local_oauth_endpoints() -> None:
    state = _state()
    metadata = {
        "issuer": LOCAL_IDP_ISSUER_URL,
        "authorization_endpoint": (
            LOCAL_IDP_ISSUER_URL + "/protocol/openid-connect/auth"
        ),
        "token_endpoint": (
            LOCAL_IDP_ISSUER_URL + "/protocol/openid-connect/token"
        ),
        "introspection_endpoint": LOCAL_IDP_PUBLIC_INTROSPECTION_URL,
        "response_types_supported": ["code"],
    }

    assert evaluate_local_idp_ready_gate(
        state,
        FINGERPRINT,
        LOCAL_IDP_ISSUER_URL,
        LOCAL_IDP_INTERNAL_DISCOVERY_URL,
        metadata,
    ) == []

    metadata["introspection_endpoint"] = (
        "https://production-idp.example.com/introspect"
    )
    blockers = evaluate_local_idp_ready_gate(
        state,
        FINGERPRINT,
        LOCAL_IDP_ISSUER_URL,
        LOCAL_IDP_INTERNAL_DISCOVERY_URL,
        metadata,
    )
    assert any("introspection_endpoint" in blocker for blocker in blockers)


def test_local_idp_rejects_non_loopback_and_external_internal_targets() -> None:
    assert validate_local_idp_urls(
        LOCAL_IDP_ISSUER_URL, LOCAL_IDP_INTROSPECTION_URL,
    ) == []

    invalid_targets = [
        (
            "https://mcp-idp.localhost:18543/realms/mcp-acceptance",
            LOCAL_IDP_INTROSPECTION_URL,
            LOCAL_IDP_INTERNAL_DISCOVERY_URL,
        ),
        (
            "https://192.0.2.10:18543/realms/mcp-acceptance",
            LOCAL_IDP_INTROSPECTION_URL,
            LOCAL_IDP_INTERNAL_DISCOVERY_URL,
        ),
        (
            LOCAL_IDP_ISSUER_URL,
            "https://external.example/realms/mcp-acceptance/introspect",
            LOCAL_IDP_INTERNAL_DISCOVERY_URL,
        ),
        (
            LOCAL_IDP_ISSUER_URL,
            "http://local-idp:18543/realms/mcp-acceptance/introspect",
            LOCAL_IDP_INTERNAL_DISCOVERY_URL,
        ),
        (
            LOCAL_IDP_ISSUER_URL,
            LOCAL_IDP_INTROSPECTION_URL,
            "https://external.example/.well-known/openid-configuration",
        ),
    ]

    for issuer, introspection, discovery in invalid_targets:
        blockers = validate_local_idp_urls(
            issuer, introspection, discovery,
        )
        assert blockers


def test_local_idp_tls_requires_public_and_internal_certificate_names() -> None:
    assert validate_local_tls_sans(
        [("IP Address", "127.0.0.1"), ("DNS", "local-idp")],
    ) == []
    blockers = validate_local_tls_sans(
        [("DNS", "localhost"), ("DNS", "local-idp")],
    )
    assert blockers == [
        "本机 IdP 证书 SAN 必须同时包含 IP:127.0.0.1 与 DNS:local-idp"
    ]


def test_local_idp_client_callback_requires_explicit_loopback() -> None:
    realm_path = (
        Path(__file__).parent
        / "keycloak"
        / "mcp-acceptance-realm.json"
    )
    realm = json.loads(realm_path.read_text(encoding="utf-8"))
    client = next(
        item for item in realm["clients"]
        if item.get("clientId") == LOCAL_INSPECTOR_CLIENT_ID
    )
    assert LOCAL_INSPECTOR_REDIRECT_URI in client["redirectUris"]
    assert validate_local_realm(realm) == []

    realm["sslRequired"] = "none"
    assert any("强制 HTTPS" in blocker for blocker in validate_local_realm(realm))
    realm["sslRequired"] = "all"

    client["redirectUris"] = ["http://localhost:6274/oauth/callback"]
    assert any("授权码 PKCE" in blocker for blocker in validate_local_realm(realm))


def test_local_idp_user_import_is_one_synthetic_user_with_secret_placeholder() -> None:
    user_import = json.loads(
        (
            Path(__file__).parent
            / "keycloak"
            / "mcp-acceptance-users-0.json"
        ).read_text(encoding="utf-8")
    )

    assert validate_local_user_import(user_import) == []

    user_import["users"][0]["credentials"][0]["value"] = "plaintext-password"
    blockers = validate_local_user_import(user_import)
    assert blockers == [
        "本机 Keycloak 用户导入文件必须只含合成测试用户和外部口令占位符"
    ]


def test_local_idp_startup_gate_requires_certificate_artifacts(
    tmp_path: Path,
) -> None:
    blockers = validate_local_tls_artifacts(tmp_path)

    assert blockers == [
        "仓库外 TLS 目录必须包含 server.crt、server.key 和 ca.pem"
    ]


def test_local_idp_discovery_rejects_external_internal_fetch_url() -> None:
    state = _state()
    metadata = {
        "issuer": LOCAL_IDP_ISSUER_URL,
        "authorization_endpoint": (
            LOCAL_IDP_ISSUER_URL + "/protocol/openid-connect/auth"
        ),
        "token_endpoint": (
            LOCAL_IDP_ISSUER_URL + "/protocol/openid-connect/token"
        ),
        "introspection_endpoint": LOCAL_IDP_PUBLIC_INTROSPECTION_URL,
        "response_types_supported": ["code"],
    }

    blockers = evaluate_local_idp_ready_gate(
        state,
        FINGERPRINT,
        LOCAL_IDP_ISSUER_URL,
        "https://external.example/.well-known/openid-configuration",
        metadata,
    )
    assert any("discovery 只能通过隔离网络" in blocker for blocker in blockers)


def test_local_trace_completion_is_separate_from_production_completion(
    tmp_path: Path,
) -> None:
    state = _state()
    assert "本机真实网关与 Trace 验收尚未标记完成" in (
        evaluate_local_completion_gate(state, FINGERPRINT)
    )

    local_acceptance = state["local_idp"]["runtime_acceptance"]
    local_acceptance["complete"] = True
    local_acceptance["source_sha256"] = FINGERPRINT
    local_acceptance["evidence"] = {
        key: True for key in LOCAL_COMPLETION_EVIDENCE
    }
    assert evaluate_local_completion_gate(state, FINGERPRINT) == []

    report_path = tmp_path / "egress-probe-result.json"
    _write_report(state, report_path)
    production_blockers = evaluate_completion_gate(
        state,
        FINGERPRINT,
        ALLOWED_HOSTS,
        "idp.acceptance.example",
        "idp.acceptance.example",
        report_path,
    )
    assert "真实隔离验收尚未标记完成" in production_blockers
