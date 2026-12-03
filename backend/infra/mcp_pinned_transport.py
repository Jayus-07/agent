"""HTTPX 传输层的已校验 DNS 地址固定。"""
from __future__ import annotations

import ipaddress
from collections.abc import Iterable

MAX_PINNED_CONNECT_ATTEMPTS = 4
MAX_PINNED_ADDRESSES = 32


class PinnedTransportConfigurationError(ValueError):
    """固定目标配置无效或 HTTPX/httpcore 内部契约不匹配。"""


def _canonical_host(host: str | bytes) -> str:
    if isinstance(host, bytes):
        host = host.decode("ascii", errors="strict")
    value = str(host).strip().rstrip(".")
    try:
        return ipaddress.ip_address(value).compressed.lower()
    except ValueError:
        try:
            return value.encode("idna").decode("ascii").lower()
        except UnicodeError as exc:
            raise PinnedTransportConfigurationError(
                "固定传输层收到无效主机名"
            ) from exc


def _canonical_addresses(addresses: Iterable[str]) -> tuple[str, ...]:
    normalized: list[str] = []
    for address in addresses:
        try:
            ip = ipaddress.ip_address(str(address))
        except ValueError as exc:
            raise PinnedTransportConfigurationError(
                "固定传输层只接受已校验的 IP 地址"
            ) from exc
        value = ip.compressed.lower()
        if value not in normalized:
            normalized.append(value)
    if not normalized:
        raise PinnedTransportConfigurationError("固定传输层缺少目标 IP 地址")
    if len(normalized) > MAX_PINNED_ADDRESSES:
        raise PinnedTransportConfigurationError("固定传输层目标地址数量超限")
    return tuple(normalized)


def _attempt_timeout(timeout: float | None, address_count: int) -> float | None:
    if timeout is None:
        return None
    return max(0.0, float(timeout) / max(1, address_count))


class _PinnedAsyncNetworkBackend:
    """只把预期 Host 的 TCP 连接送到已校验的 IP。"""

    def __init__(self, backend, host: str, addresses: tuple[str, ...]) -> None:
        self._backend = backend
        self._host = _canonical_host(host)
        self._addresses = addresses

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options=None,
    ):
        import httpcore

        if _canonical_host(host) != self._host:
            raise httpcore.ConnectError(
                "Pinned transport refused an unapproved hostname"
            )
        addresses = self._addresses[:MAX_PINNED_CONNECT_ATTEMPTS]
        per_attempt_timeout = _attempt_timeout(timeout, len(addresses))
        last_error: Exception | None = None
        for address in addresses:
            try:
                return await self._backend.connect_tcp(
                    address,
                    port,
                    timeout=per_attempt_timeout,
                    local_address=local_address,
                    socket_options=socket_options,
                )
            except Exception as exc:  # noqa: BLE001 — 固定 IP 逐个尝试
                last_error = exc
        if last_error is not None:
            raise last_error
        raise httpcore.ConnectError("Pinned transport has no usable address")

    async def connect_unix_socket(
        self, path: str, timeout: float | None = None, socket_options=None,
    ):
        return await self._backend.connect_unix_socket(
            path, timeout=timeout, socket_options=socket_options,
        )

    async def sleep(self, seconds: float) -> None:
        await self._backend.sleep(seconds)


class _PinnedSyncNetworkBackend:
    """同步 HTTPX 使用的固定目标网络后端。"""

    def __init__(self, backend, host: str, addresses: tuple[str, ...]) -> None:
        self._backend = backend
        self._host = _canonical_host(host)
        self._addresses = addresses

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options=None,
    ):
        import httpcore

        if _canonical_host(host) != self._host:
            raise httpcore.ConnectError(
                "Pinned transport refused an unapproved hostname"
            )
        addresses = self._addresses[:MAX_PINNED_CONNECT_ATTEMPTS]
        per_attempt_timeout = _attempt_timeout(timeout, len(addresses))
        last_error: Exception | None = None
        for address in addresses:
            try:
                return self._backend.connect_tcp(
                    address,
                    port,
                    timeout=per_attempt_timeout,
                    local_address=local_address,
                    socket_options=socket_options,
                )
            except Exception as exc:  # noqa: BLE001 — 固定 IP 逐个尝试
                last_error = exc
        if last_error is not None:
            raise last_error
        raise httpcore.ConnectError("Pinned transport has no usable address")

    def connect_unix_socket(
        self, path: str, timeout: float | None = None, socket_options=None,
    ):
        return self._backend.connect_unix_socket(
            path, timeout=timeout, socket_options=socket_options,
        )


def _validate_addresses(
    host: str, addresses: tuple[str, ...], *, allow_private: bool,
) -> None:
    """在实际传输层再次执行 IP 策略，防止调用者绕过 URL 守卫。"""
    from backend.tools.url_guard import _validate_resolved_ips

    canonical_host = _canonical_host(host)
    try:
        host_ip = ipaddress.ip_address(canonical_host)
    except ValueError:
        host_ip = None
    if host_ip is not None and host_ip.compressed.lower() not in addresses:
        raise PinnedTransportConfigurationError(
            "固定目标 IP 与 URL 中的字面 IP 不匹配"
        )
    try:
        _validate_resolved_ips(host, addresses, allow_private=allow_private)
    except ValueError as exc:
        raise PinnedTransportConfigurationError(
            "固定目标 IP 未通过 SSRF 地址策略"
        ) from exc


def create_pinned_async_transport(
    host: str,
    addresses: Iterable[str],
    *,
    allow_private: bool = False,
):
    """创建异步 HTTPX 传输层；URL Host 与 TLS SNI 保持原始域名。"""
    import httpx

    pinned_addresses = _canonical_addresses(addresses)
    _validate_addresses(host, pinned_addresses, allow_private=allow_private)
    transport = httpx.AsyncHTTPTransport(trust_env=False, retries=0)
    pool = getattr(transport, "_pool", None)
    backend = getattr(pool, "_network_backend", None)
    if backend is None:
        raise PinnedTransportConfigurationError(
            "当前 HTTPX/httpcore 不支持固定目标传输"
        )
    pool._network_backend = _PinnedAsyncNetworkBackend(
        backend, host, pinned_addresses,
    )
    return transport


def create_pinned_sync_transport(
    host: str,
    addresses: Iterable[str],
    *,
    allow_private: bool = False,
):
    """创建同步 HTTPX 传输层；URL Host 与 TLS SNI 保持原始域名。"""
    import httpx

    pinned_addresses = _canonical_addresses(addresses)
    _validate_addresses(host, pinned_addresses, allow_private=allow_private)
    transport = httpx.HTTPTransport(trust_env=False, retries=0)
    pool = getattr(transport, "_pool", None)
    backend = getattr(pool, "_network_backend", None)
    if backend is None:
        raise PinnedTransportConfigurationError(
            "当前 HTTPX/httpcore 不支持固定目标传输"
        )
    pool._network_backend = _PinnedSyncNetworkBackend(
        backend, host, pinned_addresses,
    )
    return transport


__all__ = [
    "MAX_PINNED_ADDRESSES",
    "MAX_PINNED_CONNECT_ATTEMPTS",
    "PinnedTransportConfigurationError",
    "create_pinned_async_transport",
    "create_pinned_sync_transport",
]
