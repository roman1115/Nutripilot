"""SSRF validation for user-configured remote Streamable HTTP MCP endpoints."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable
from urllib.parse import urlsplit, urlunsplit

DNSResolver = Callable[[str, int], Awaitable[list[str]]]


class SSRFBlockedError(ValueError):
    """Raised when an external MCP URL targets a disallowed scheme or private network."""


def _is_disallowed_ip(raw_ip: str) -> bool:
    try:
        parsed = ipaddress.ip_address(raw_ip)
    except ValueError:
        return True
    candidates = [parsed]
    if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped is not None:
        candidates.append(parsed.ipv4_mapped)
    for ip_obj in candidates:
        if (
            ip_obj.is_loopback
            or ip_obj.is_private
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_unspecified
            or ip_obj.is_reserved
            or not ip_obj.is_global
        ):
            return True
    return False


async def _default_dns_resolver(host: str, port: int) -> list[str]:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    ips: list[str] = []
    for info in infos:
        sockaddr = info[4]
        if sockaddr and isinstance(sockaddr[0], str):
            ips.append(sockaddr[0])
    return list(dict.fromkeys(ips))


async def validate_mcp_endpoint(
    url: str,
    *,
    production: bool,
    allowlist_hosts: tuple[str, ...] = (),
    dns_resolver: DNSResolver | None = None,
) -> str:
    """Validate and normalize a remote MCP URL, blocking private and metadata networks."""

    cleaned = url.strip()
    if not cleaned or len(cleaned) > 512:
        raise SSRFBlockedError("MCP endpoint must be between 1 and 512 characters.")
    parts = urlsplit(cleaned)
    allowed_schemes = {"https"} if production else {"http", "https"}
    if parts.scheme.casefold() not in allowed_schemes:
        expected = "https://" if production else "http:// or https://"
        raise SSRFBlockedError(f"MCP endpoint must use {expected}.")
    if parts.username or parts.password:
        raise SSRFBlockedError("MCP endpoint must not contain embedded credentials.")
    hostname = (parts.hostname or "").strip().casefold()
    if not hostname:
        raise SSRFBlockedError("MCP endpoint must specify a valid host.")
    try:
        port = parts.port
    except ValueError as exc:
        raise SSRFBlockedError("MCP endpoint contains an invalid port.") from exc
    if production and port not in {None, 443}:
        raise SSRFBlockedError("Production mode only allows standard HTTPS port 443.")

    path = parts.path.rstrip("/") or "/mcp"
    normalized = urlunsplit(
        (parts.scheme.casefold(), parts.netloc, path, parts.query, "")
    )

    normalized_allowlist = set() if production else {h.casefold() for h in allowlist_hosts if h}
    if hostname in normalized_allowlist:
        return normalized

    if hostname in {"localhost", "localhost.localdomain"} or hostname.endswith(".local"):
        raise SSRFBlockedError("MCP endpoint cannot target localhost or local domains.")

    try:
        ip_literal = ipaddress.ip_address(hostname)
    except ValueError:
        ip_literal = None

    if ip_literal is not None:
        if _is_disallowed_ip(str(ip_literal)):
            raise SSRFBlockedError("MCP endpoint cannot target private or loopback IP addresses.")
        return normalized

    resolver = dns_resolver or _default_dns_resolver
    effective_port = port or (443 if parts.scheme.casefold() == "https" else 80)
    try:
        resolved_ips = await resolver(hostname, effective_port)
    except Exception as exc:
        raise SSRFBlockedError("MCP endpoint hostname could not be resolved safely.") from exc

    if not resolved_ips:
        raise SSRFBlockedError("MCP endpoint hostname resolved to no reachable IP addresses.")
    if any(_is_disallowed_ip(ip) for ip in resolved_ips):
        raise SSRFBlockedError("MCP endpoint resolved to a disallowed internal network address.")

    return normalized
