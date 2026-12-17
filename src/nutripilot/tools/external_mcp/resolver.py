"""Per-request user-scoped tool resolver isolating dynamic read-only extensions."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict

from nutripilot.config import Settings
from nutripilot.domain.extensions import (
    CustomMCPServer,
    RunOptions,
    classify_mcp_tool_readonly,
    make_external_mcp_tool_name,
    parse_external_mcp_tool_name,
)
from nutripilot.infrastructure.extensions_crypto import ExtensionsSecretBox
from nutripilot.infrastructure.extensions_store import ExtensionsStore
from nutripilot.tools.external_mcp.client import ExternalMCPClient
from nutripilot.tools.models import ToolAccess, ToolCitation, ToolContext, ToolDefinition
from nutripilot.tools.web_research.provider import WebResearchProvider
from nutripilot.tools.web_research.tools import build_web_research_tools


class ExternalMCPCallArgs(BaseModel):
    """Permissive validated JSON object wrapper for dynamic external MCP schemas."""

    model_config = ConfigDict(extra="allow")


class ScopedToolResolver:
    """Resolve user-specific web research and custom read-only MCP tools per run."""

    def __init__(
        self,
        *,
        settings: Settings,
        extensions_store: ExtensionsStore | None = None,
        secret_box: ExtensionsSecretBox | None = None,
        web_research_provider: WebResearchProvider | None = None,
        external_mcp_client: ExternalMCPClient | None = None,
    ) -> None:
        self.settings = settings
        self.extensions_store = extensions_store
        self.secret_box = secret_box or ExtensionsSecretBox.from_settings(settings)
        self.web_research_provider = web_research_provider
        self.external_mcp_client = external_mcp_client or ExternalMCPClient()

    def resolve_web_research_tools(self, run_options: RunOptions) -> dict[str, ToolDefinition]:
        if self.web_research_provider is None or run_options.web_research_mode == "off":
            return {}
        all_web_tools = build_web_research_tools(
            self.web_research_provider,
            default_max_results=self.settings.web_research_max_results,
            timeout_seconds=self.settings.web_research_timeout_seconds,
        )
        if run_options.web_research_mode == "search":
            return {"web_search": all_web_tools["web_search"]}
        return all_web_tools

    async def resolve_external_mcp_tools(
        self,
        *,
        user_id: int,
        enabled_full_names: list[str] | None = None,
    ) -> dict[str, ToolDefinition]:
        if self.extensions_store is None:
            return {}
        requested_filter = set(enabled_full_names) if enabled_full_names is not None else None
        if requested_filter is not None and not requested_filter:
            return {}

        servers = await self.extensions_store.list_mcp_servers(user_id, include_deleted=False)
        tools: dict[str, ToolDefinition] = {}
        for server in servers:
            if not server.enabled or server.deleted_at is not None:
                continue
            for tool_meta in server.discovered_tools:
                if tool_meta.name not in server.enabled_tool_names:
                    continue
                if not tool_meta.read_only_allowed:
                    continue
                allowed, _ = classify_mcp_tool_readonly(tool_meta.name, tool_meta.annotations)
                if not allowed:
                    continue
                full_name = make_external_mcp_tool_name(server.name, tool_meta.name)
                if requested_filter is not None and full_name not in requested_filter:
                    continue
                tools[full_name] = self._wrap_mcp_tool(
                    server=server,
                    tool_name=tool_meta.name,
                    full_name=full_name,
                    description=tool_meta.description or f"Read-only tool {tool_meta.name}",
                    input_schema=tool_meta.input_schema,
                )
        return tools

    async def resolve_tools(
        self,
        *,
        user_id: int,
        run_options: RunOptions,
    ) -> dict[str, ToolDefinition]:
        """Resolve all per-turn read-only dynamic tools (excluding built-ins and subagents)."""

        resolved: dict[str, ToolDefinition] = {}
        resolved.update(self.resolve_web_research_tools(run_options))
        if run_options.enabled_mcp_tools:
            resolved.update(
                await self.resolve_external_mcp_tools(
                    user_id=user_id,
                    enabled_full_names=run_options.enabled_mcp_tools,
                )
            )
        return resolved

    async def resolve_for_subagent(
        self,
        *,
        user_id: int,
        allowed_tools: list[str],
        run_options: RunOptions,
        builtin_tools: Mapping[str, ToolDefinition],
    ) -> dict[str, ToolDefinition]:
        """Resolve a strictly read-only tool subset for a subagent execution."""

        web_tools = self.resolve_web_research_tools(run_options)
        mcp_candidates = [
            name for name in allowed_tools if parse_external_mcp_tool_name(name) is not None
        ]
        # Subagents may only invoke external MCP tools that are both allowed by the user
        # and active in the current run_options (if explicitly specified).
        if mcp_candidates and run_options.enabled_mcp_tools:
            mcp_candidates = [
                name for name in mcp_candidates if name in set(run_options.enabled_mcp_tools)
            ]
        elif mcp_candidates and not run_options.enabled_mcp_tools:
            mcp_candidates = []
        mcp_tools = (
            await self.resolve_external_mcp_tools(
                user_id=user_id, enabled_full_names=mcp_candidates
            )
            if mcp_candidates
            else {}
        )

        selected: dict[str, ToolDefinition] = {}
        for name in allowed_tools:
            if name in web_tools:
                selected[name] = web_tools[name]
            elif name in mcp_tools:
                selected[name] = mcp_tools[name]
            elif name in builtin_tools and builtin_tools[name].access is ToolAccess.READ:
                selected[name] = builtin_tools[name]
        return selected

    def _wrap_mcp_tool(
        self,
        *,
        server: CustomMCPServer,
        tool_name: str,
        full_name: str,
        description: str,
        input_schema: dict[str, Any],
    ) -> ToolDefinition:
        production = self.settings.app_mode == "production"
        allowlist = self.settings.external_mcp_allowlist
        max_bytes = self.settings.external_mcp_max_response_bytes

        async def handler(
            arguments: BaseModel, context: ToolContext
        ) -> tuple[dict[str, Any], list[ToolCitation]]:
            if context.user_id != server.user_id:
                raise PermissionError("External MCP server ownership mismatch")
            payload = arguments.model_dump(mode="json")
            return await self.external_mcp_client.call_readonly_tool(
                server,
                tool_name,
                payload,
                secret_box=self.secret_box,
                production=production,
                allowlist_hosts=allowlist,
                max_response_bytes=max_bytes,
            )

        return ToolDefinition(
            name=full_name,
            description=f"[External Read-Only MCP: {server.display_name}] {description}",
            arguments_model=ExternalMCPCallArgs,
            handler=handler,
            access=ToolAccess.READ,
            timeout_seconds=server.timeout_seconds,
            max_retries=1,
            source="external_mcp",
            private_arguments=True,
            json_schema_override=input_schema or {"type": "object", "properties": {}},
        )
