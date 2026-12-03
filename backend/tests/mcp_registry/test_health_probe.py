"""MCP 连接健康巡检的无网络安全边界回归。"""

from __future__ import annotations

import pytest

from backend.infra.mcp_registry import health, probe


@pytest.mark.parametrize(
    ("transport", "network_scope", "expected_private"),
    [
        ("http_api", "public", False),
        ("http_api", "private", True),
        ("streamable_http", "public", False),
        ("streamable_http", "private", True),
    ],
)
def test_probe_once_passes_reviewed_network_scope(
    monkeypatch: pytest.MonkeyPatch,
    transport: str,
    network_scope: str,
    expected_private: bool,
) -> None:
    observed: dict[str, object] = {}

    def fake_http_probe(
        _base_url: str,
        _headers: dict[str, str] | None,
        *,
        allow_private: bool,
    ) -> tuple[int, bool, str]:
        observed["allow_private"] = allow_private
        return 1, True, ""

    def fake_mcp_probe(
        _base_url: str,
        _timeout: float,
        _headers: dict[str, str] | None,
        *,
        allow_private: bool,
    ) -> tuple[int, bool, str, int]:
        observed["allow_private"] = allow_private
        return 1, True, "", 2

    monkeypatch.setattr(probe, "conn_headers", lambda *_args: {})
    monkeypatch.setattr(probe, "probe_http_api", fake_http_probe)
    monkeypatch.setattr(probe, "probe_mcp_tools", fake_mcp_probe)
    monkeypatch.setattr(
        health,
        "_record",
        lambda _conn, result, source: observed.update(
            recorded_result=result,
            recorded_source=source,
        ),
    )

    result = health.probe_once(
        {
            "id": "mcp_conn_health_test",
            "name": "health-test",
            "base_url": "https://mcp.example.test",
            "transport": transport,
            "auth_type": "none",
            "network_scope": network_scope,
            "probe_fail_count": 0,
        }
    )

    assert observed["allow_private"] is expected_private
    assert observed["recorded_result"] == result
    assert observed["recorded_source"] == "monitor"


def test_monitor_query_excludes_user_delegated_oauth(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    statements: list[str] = []
    monkeypatch.setattr(
        health,
        "_query_all",
        lambda sql, _params=None: statements.append(sql) or [],
    )

    assert health._load_enabled_connections() == []
    normalized_sql = " ".join(statements[0].split())
    assert "auth_type <> 'oauth_on_behalf_of'" in normalized_sql
