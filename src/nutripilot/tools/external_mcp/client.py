"""Sandboxed discovery and read-only execution client for user custom MCP servers."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel

from nutripilot.domain.extensions import (
    MAX_DISCOVERED_TOOLS_PER_SERVER,
    CustomMCPServer,
    DiscoveredMCPTool,
    MCPConnectionTestResult,
    MCPTestStatus,
    classify_mcp_tool_readonly,
    sanitise_untrusted_text,
)
from nutripilot.infrastructure.extensions_crypto import ExtensionsSecretBox
from nutripilot.tools.errors import ToolRuntimeError
from nutripilot.tools.external_mcp.ssrf import DNSResolver, SSRFBlockedError, validate_mcp_endpoint
from nutripilot.tools.mcp.models import RemoteToolSpec
from nutripilot.tools.mcp.transport import MCPTransport, StreamableHTTPMCPTransport
from nutripilot.tools.models import ToolCitation

TransportFactory = Callable[[str, dict[str, str] | None, float], MCPTransport]


def _default_transport_factory(
    url: str, headers: dict[str, str] | None, timeout_seconds: float
) -> MCPTransport:
    return StreamableHTTPMCPTransport(
        url,
        headers=headers,
        timeout_seconds=timeout_seconds,
        follow_redirects=False,
        allow_text_fallback=True,
    )


def _sanitise_schema(value: Any, *, depth: int = 0) -> dict[str, Any]:
    if not isinstance(value, dict) or depth > 6:
        return {"type": "object", "properties": {}}
    cleaned: dict[str, Any] = {}
    for idx, (key, item) in enumerate(value.items()):
        if idx >= 40:
            break
        k = str(key)[:80]
        if isinstance(item, dict):
            cleaned[k] = _sanitise_schema(item, depth=depth + 1)
        elif isinstance(item, list):
            cleaned[k] = [
                _sanitise_schema(elem, depth=depth + 1)
                if isinstance(elem, dict)
                else sanitise_untrusted_text(str(elem), max_chars=200)
                for elem in item[:20]
            ]
        elif isinstance(item, (bool, int, float)) or item is None:
            cleaned[k] = item
        else:
            cleaned[k] = sanitise_untrusted_text(str(item), max_chars=240)
    return cleaned


def _sanitise_external_json(value: Any, *, depth: int = 0) -> Any:
    if depth > 8:
        raise ToolRuntimeError(
            "EXTERNAL_MCP_INVALID_RESPONSE",
            "The external MCP tool response was nested too deeply.",
        )
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return sanitise_untrusted_text(value, max_chars=4000)
    if isinstance(value, BaseModel):
        return _sanitise_external_json(value.model_dump(mode="json"), depth=depth + 1)
    if isinstance(value, list):
        return [_sanitise_external_json(item, depth=depth + 1) for item in value[:100]]
    if isinstance(value, dict):
        return {
            sanitise_untrusted_text(str(key), max_chars=200): _sanitise_external_json(
                item, depth=depth + 1
            )
            for key, item in list(value.items())[:100]
        }
    raise ToolRuntimeError(
        "EXTERNAL_MCP_INVALID_RESPONSE",
        "The external MCP tool response was not valid JSON data.",
    )


def _classify_discovery_exception(exc: Exception) -> tuple[MCPTestStatus, str]:
    detail = str(exc)
    lowered = detail.casefold()
    if any(code in lowered for code in ("401", "403", "unauthorized", "forbidden")):
        return "auth_failed", "MCP 认证被拒绝（401/403），请核对 Header 与 Token。"
    if isinstance(exc, TimeoutError) or "timeout" in lowered or "timed out" in lowered:
        return "unreachable", "连接外部 MCP 超时，请确认服务可达且支持 Streamable HTTP。"
    if any(
        token in lowered
        for token in ("connect", "connection", "name or service not known", "nodename")
    ):
        return "unreachable", "无法连接到外部 MCP 端点，请检查地址与网络状态。"
    return "protocol_error", "外部端点未能完成标准 Streamable HTTP MCP 握手。"


class ExternalMCPClient:
    """Client for safe SSRF-checked discovery and read-only tool calls against user MCP servers."""

    def __init__(
        self,
        *,
        transport_factory: TransportFactory | None = None,
        dns_resolver: DNSResolver | None = None,
    ) -> None:
        self._transport_factory = transport_factory or _default_transport_factory
        self._dns_resolver = dns_resolver

    @staticmethod
    def _build_headers(
        server: CustomMCPServer, secret_box: ExtensionsSecretBox
    ) -> dict[str, str] | None:
        if not server.auth_header_name or not server.auth_token_ciphertext:
            return None
        token = secret_box.decrypt(server.auth_token_ciphertext)
        return {server.auth_header_name: token}

    async def discover(
        self,
        server: CustomMCPServer,
        *,
        secret_box: ExtensionsSecretBox,
        production: bool,
        allowlist_hosts: tuple[str, ...] = (),
    ) -> MCPConnectionTestResult:
        tested_at = datetime.now(UTC)
        try:
            normalized_url = await validate_mcp_endpoint(
                server.endpoint,
                production=production,
                allowlist_hosts=allowlist_hosts,
                dns_resolver=self._dns_resolver,
            )
        except SSRFBlockedError as exc:
            return MCPConnectionTestResult(
                status="ssrf_blocked",
                message=str(exc),
                tested_at=tested_at,
            )

        headers = self._build_headers(server, secret_box)
        transport = self._transport_factory(normalized_url, headers, server.timeout_seconds)
        try:
            specs: list[RemoteToolSpec] = await asyncio.wait_for(
                transport.list_tools(), timeout=server.timeout_seconds
            )
        except Exception as exc:
            status, message = _classify_discovery_exception(exc)
            return MCPConnectionTestResult(
                status=status,
                message=message,
                tested_at=tested_at,
            )

        discovered: list[DiscoveredMCPTool] = []
        allowed_count = 0
        blocked_count = 0
        for spec in specs[:MAX_DISCOVERED_TOOLS_PER_SERVER]:
            allowed, blocked_reason = classify_mcp_tool_readonly(spec.name, spec.annotations)
            if allowed:
                allowed_count += 1
            else:
                blocked_count += 1
            discovered.append(
                DiscoveredMCPTool(
                    name=spec.name[:128],
                    description=sanitise_untrusted_text(spec.description, max_chars=500),
                    input_schema=_sanitise_schema(spec.input_schema),
                    annotations=dict(spec.annotations),
                    read_only_allowed=allowed,
                    blocked_reason=blocked_reason,
                )
            )

        if not discovered:
            return MCPConnectionTestResult(
                status="empty",
                message="连接成功，但对方 MCP 未暴露任何工具。",
                discovered_tools=[],
                allowed_count=0,
                blocked_count=0,
                tested_at=tested_at,
            )
        if allowed_count == 0:
            return MCPConnectionTestResult(
                status="all_blocked",
                message=(
                    f"发现 {len(discovered)} 个工具，但全部因非只读或写操作命名被安全门禁拦截。"
                ),
                discovered_tools=discovered,
                allowed_count=0,
                blocked_count=blocked_count,
                tested_at=tested_at,
            )
        return MCPConnectionTestResult(
            status="ok",
            message=(
                f"连接成功：共发现 {len(discovered)} 个工具，其中 {allowed_count} 个只读可用"
                + (f"，{blocked_count} 个非只读已拦截。" if blocked_count else "。")
            ),
            discovered_tools=discovered,
            allowed_count=allowed_count,
            blocked_count=blocked_count,
            tested_at=tested_at,
        )

    async def call_readonly_tool(
        self,
        server: CustomMCPServer,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        secret_box: ExtensionsSecretBox,
        production: bool,
        allowlist_hosts: tuple[str, ...] = (),
        max_response_bytes: int = 65_536,
    ) -> tuple[dict[str, Any], list[ToolCitation]]:
        if not server.enabled or server.deleted_at is not None:
            raise ToolRuntimeError(
                "EXTERNAL_MCP_DISABLED",
                "The requested custom MCP server is currently disabled.",
            )
        if tool_name not in server.enabled_tool_names:
            raise ToolRuntimeError(
                "EXTERNAL_MCP_TOOL_DISABLED",
                "The requested custom MCP tool is not enabled for this user.",
            )
        tool_meta = next(
            (item for item in server.discovered_tools if item.name == tool_name),
            None,
        )
        if tool_meta is None or not tool_meta.read_only_allowed:
            raise ToolRuntimeError(
                "EXTERNAL_MCP_READONLY_VIOLATION",
                "Only verified read-only external MCP tools may be invoked.",
            )
        allowed_now, _ = classify_mcp_tool_readonly(tool_name, tool_meta.annotations)
        if not allowed_now:
            raise ToolRuntimeError(
                "EXTERNAL_MCP_READONLY_VIOLATION",
                "The requested external MCP tool failed read-only classification.",
            )

        try:
            normalized_url = await validate_mcp_endpoint(
                server.endpoint,
                production=production,
                allowlist_hosts=allowlist_hosts,
                dns_resolver=self._dns_resolver,
            )
        except SSRFBlockedError as exc:
            raise ToolRuntimeError("EXTERNAL_MCP_SSRF_BLOCKED", str(exc)) from exc

        headers = self._build_headers(server, secret_box)
        transport = self._transport_factory(normalized_url, headers, server.timeout_seconds)
        try:
            raw = await asyncio.wait_for(
                transport.call_tool(tool_name, arguments),
                timeout=server.timeout_seconds,
            )
        except TimeoutError as exc:
            raise ToolRuntimeError(
                "EXTERNAL_MCP_TIMEOUT",
                "The external MCP tool timed out.",
                retryable=True,
            ) from exc
        except ToolRuntimeError:
            raise
        except Exception as exc:
            raise ToolRuntimeError(
                "EXTERNAL_MCP_UNAVAILABLE",
                "The external MCP tool is temporarily unavailable.",
                retryable=True,
            ) from exc

        sanitised = _sanitise_external_json(raw)
        encoded = json.dumps(sanitised, ensure_ascii=False, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > max_response_bytes:
            raise ToolRuntimeError(
                "EXTERNAL_MCP_RESPONSE_TOO_LARGE",
                "The external MCP tool response exceeded the permitted payload size.",
            )

        excerpt = sanitise_untrusted_text(encoded, max_chars=400)
        citation = ToolCitation(
            source_id=f"ext_mcp:{server.name}:{tool_name}",
            title=f"{server.display_name} · {tool_name}",
            uri=None,
            excerpt=excerpt,
            metadata={
                "trust_level": "external_mcp_unverified",
                "source_kind": "external_mcp_unverified",
                "server": server.name,
                "tool": tool_name,
            },
        )
        return (
            {
                "source_kind": "external_mcp_unverified",
                "server": server.name,
                "tool": tool_name,
                "result": sanitised,
            },
            [citation],
        )
