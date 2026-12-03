"""仅供 MCP 本地 mock 测试显式放行 loopback。"""


def allow_private_loopback_for_mcp_mock(monkeypatch) -> None:
    """只为声明 private 范围的本地 mock 暂时放行 loopback。

    生产 URL 守卫仍拒绝 loopback；其他地址继续走原有 SSRF 校验。
    """
    from backend.tools import url_guard

    original = url_guard._blocked_reason

    def _blocked_reason(ip, *, allow_private: bool):
        if allow_private and ip.is_loopback:
            return None
        return original(ip, allow_private=allow_private)

    monkeypatch.setattr(url_guard, "_blocked_reason", _blocked_reason)
