"""SSRF validation and safe HTTP client helpers for webhook URLs."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Iterable
from typing import Any
from urllib.parse import urlsplit

import httpcore
import httpx

MAX_WEBHOOK_RESPONSE_BYTES = 65536  # 64 KB
ALLOWED_WEBHOOK_SCHEME = "https"
ALLOWED_WEBHOOK_PORT = 443


class SSRFValidationError(ValueError):
    """Raised when a webhook target URL fails SSRF validation."""


def is_global_ip(ip_str: str) -> bool:
    """Return True iff the IP address (including IPv4-mapped IPv6) is globally routable."""
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return False

    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped

    return (
        ip.is_global
        and not ip.is_private
        and not ip.is_loopback
        and not ip.is_link_local
        and not ip.is_multicast
        and not ip.is_reserved
        and not ip.is_unspecified
    )


def validate_webhook_url_static(url: str) -> tuple[str, int]:
    """Perform static validation on a webhook target URL.

    Enforces:
    - HTTPS scheme only
    - Port 443 only (explicit or default)
    - No userinfo (user:pass@host)
    - No whitespace or control characters
    - Non-empty hostname, not localhost, and if IP literal, globally routable
    """
    if not isinstance(url, str) or not url:
        raise SSRFValidationError("target_url must be a non-empty string")

    if any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in url):
        raise SSRFValidationError("target_url must not contain whitespace or control characters")

    parsed = urlsplit(url)
    if parsed.scheme.lower() != ALLOWED_WEBHOOK_SCHEME:
        raise SSRFValidationError("target_url must use HTTPS protocol")

    if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
        raise SSRFValidationError("target_url must not contain userinfo")

    hostname = parsed.hostname
    if not hostname:
        raise SSRFValidationError("target_url must contain a valid hostname")

    try:
        port = parsed.port
    except ValueError as exc:
        raise SSRFValidationError("target_url has an invalid port") from exc

    if port is not None and port != ALLOWED_WEBHOOK_PORT:
        raise SSRFValidationError("target_url must use port 443")

    normalized_host = hostname.rstrip(".").lower()
    if (
        not normalized_host
        or normalized_host in {"localhost", "localhost.localdomain"}
        or normalized_host.endswith(".localhost")
    ):
        raise SSRFValidationError("target_url hostname is not allowed")

    # If hostname is an IP literal, validate it immediately
    try:
        ipaddress.ip_address(normalized_host)
    except ValueError:
        pass
    else:
        if not is_global_ip(normalized_host):
            raise SSRFValidationError("target_url IP address is not globally routable")

    return normalized_host, ALLOWED_WEBHOOK_PORT


async def resolve_and_validate_host(hostname: str, port: int = ALLOWED_WEBHOOK_PORT) -> list[str]:
    """Resolve hostname via async DNS and verify every returned IP is globally routable."""
    if port != ALLOWED_WEBHOOK_PORT:
        raise SSRFValidationError("Only port 443 is allowed for webhook delivery")

    # Handle IP literal directly without DNS lookup
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        pass
    else:
        if not is_global_ip(hostname):
            raise SSRFValidationError("Target IP address is not globally routable")
        return [hostname]

    loop = asyncio.get_running_loop()
    try:
        addr_infos = await loop.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise SSRFValidationError("Could not resolve target hostname") from exc

    if not addr_infos:
        raise SSRFValidationError("Could not resolve target hostname")

    validated_ips: list[str] = []
    seen: set[str] = set()
    for _family, _socktype, _proto, _canonname, sockaddr in addr_infos:
        ip_str = str(sockaddr[0])
        if not is_global_ip(ip_str):
            raise SSRFValidationError("Target URL resolves to a disallowed IP address")
        if ip_str not in seen:
            seen.add(ip_str)
            validated_ips.append(ip_str)

    if not validated_ips:
        raise SSRFValidationError("No valid global IP addresses resolved for target URL")

    return validated_ips


async def resolve_and_validate_webhook_url(url: str) -> list[str]:
    """Run full static + DNS SSRF validation for a webhook URL."""
    hostname, port = validate_webhook_url_static(url)
    return await resolve_and_validate_host(hostname, port)


class SSRFSafeNetworkBackend(httpcore.AnyIOBackend):
    """Network backend that validates DNS and pins the resolved global IP right before TCP connect."""

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,  # noqa: ASYNC109
        local_address: str | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        validated_ips = await resolve_and_validate_host(host, port)
        return await super().connect_tcp(
            host=validated_ips[0],
            port=port,
            timeout=timeout,
            local_address=local_address,
            socket_options=socket_options,
        )


def create_ssrf_safe_async_client(timeout: float = 10.0) -> httpx.AsyncClient:
    """Create an httpx.AsyncClient configured with SSRF-safe transport and redirects disabled."""
    transport = httpx.AsyncHTTPTransport()
    pool = getattr(transport, "_pool", None)
    if pool is not None and hasattr(pool, "_network_backend"):
        pool._network_backend = SSRFSafeNetworkBackend()
    return httpx.AsyncClient(
        timeout=timeout,
        follow_redirects=False,
        transport=transport,
    )


async def read_response_capped(
    response: httpx.Response,
    max_bytes: int = MAX_WEBHOOK_RESPONSE_BYTES,
) -> bytes:
    """Stream response body up to max_bytes to prevent unbounded memory consumption."""
    chunks: list[bytes] = []
    total = 0
    async for chunk in response.aiter_bytes():
        remaining = max_bytes - total
        if remaining <= 0:
            break
        if len(chunk) > remaining:
            chunks.append(chunk[:remaining])
            total += remaining
            break
        chunks.append(chunk)
        total += len(chunk)
    return b"".join(chunks)
