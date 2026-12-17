"""Application service for web research capabilities, custom read-only MCPs, and subagents."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from nutripilot.agent.subagents.builtin import is_builtin_subagent, list_effective_subagents
from nutripilot.config import Settings
from nutripilot.domain.extensions import (
    ALLOWED_SUBAGENT_BUILTIN_READ_TOOLS,
    MAX_CUSTOM_SUBAGENTS_PER_USER,
    MAX_MCP_SERVERS_PER_USER,
    CustomMCPServer,
    CustomMCPServerView,
    EffectiveSubagent,
    MCPConnectionTestResult,
    classify_mcp_tool_readonly,
    make_external_mcp_tool_name,
    parse_external_mcp_tool_name,
    sanitise_untrusted_text,
    validate_subagent_system_prompt,
)
from nutripilot.infrastructure.extensions_crypto import ExtensionsSecretBox
from nutripilot.infrastructure.extensions_store import (
    ExtensionsConflictError,
    ExtensionsNotFoundError,
    ExtensionsStore,
    ExtensionsValidationError,
)
from nutripilot.tools.external_mcp.client import ExternalMCPClient
from nutripilot.tools.external_mcp.ssrf import validate_mcp_endpoint
from nutripilot.tools.web_research.provider import WebResearchProvider

_BUILTIN_READ_TOOL_LABELS: dict[str, tuple[str, str]] = {
    "get_user_profile": ("用户饮食档案", "画像与安全约束"),
    "get_user_feedback": ("用户历史反馈", "画像与安全约束"),
    "get_weather_context": ("本地天气上下文", "环境上下文"),
    "search_meals": ("检索站内推荐菜品", "菜谱与营养库"),
    "get_nutrition": ("查询菜品营养估算", "菜谱与营养库"),
    "get_recipe": ("查询标准菜谱做法", "菜谱与营养库"),
    "query_dietary_guidelines": ("查询膳食指南", "菜谱与营养库"),
    "search_foods": ("检索食物档案", "饮食记录与目标"),
    "get_diet_logs": ("查询饮食摄入记录", "饮食记录与目标"),
    "get_meal_plans": ("查询近期周餐单", "饮食记录与目标"),
    "get_nutrition_targets": ("查询生效营养目标", "饮食记录与目标"),
    "get_day_summary": ("查询单日摄入汇总", "饮食记录与目标"),
    "get_week_summary": ("查询周摄入汇总", "饮食记录与目标"),
    "get_recommendation_context": ("查询推荐上下文", "饮食记录与目标"),
    "search_personal_recipes": ("检索私人食谱", "私人食谱库"),
    "get_personal_recipe": ("查询私人食谱详情", "私人食谱库"),
    "web_search": ("联网搜索（受本轮开关门控）", "联网研究"),
    "deep_research": ("深度研究（受本轮开关门控）", "联网研究"),
}


class ExtensionsService:
    """Coordinate user-scoped read-only extension configurations safely."""

    def __init__(
        self,
        *,
        settings: Settings,
        store: ExtensionsStore,
        secret_box: ExtensionsSecretBox,
        external_mcp_client: ExternalMCPClient | None = None,
        web_research_provider: WebResearchProvider | None = None,
    ) -> None:
        self.settings = settings
        self.store = store
        self.secret_box = secret_box
        self.external_mcp_client = external_mcp_client or ExternalMCPClient()
        self.web_research_provider = web_research_provider

    @property
    def _is_production(self) -> bool:
        return self.settings.app_mode == "production"

    async def _active_mcp_tool_names(self, user_id: int) -> set[str]:
        servers = await self.store.list_mcp_servers(user_id, include_deleted=False)
        active: set[str] = set()
        for server in servers:
            if not server.enabled or server.deleted_at is not None:
                continue
            for tool in server.discovered_tools:
                if tool.name not in server.enabled_tool_names:
                    continue
                if not tool.read_only_allowed:
                    continue
                allowed, _ = classify_mcp_tool_readonly(tool.name, tool.annotations)
                if allowed:
                    active.add(make_external_mcp_tool_name(server.name, tool.name))
        return active

    @staticmethod
    def _serialize_subagent(
        agent: EffectiveSubagent, *, active_mcp_tools: set[str]
    ) -> dict[str, Any]:
        stale_tools = [
            name
            for name in agent.allowed_tools
            if parse_external_mcp_tool_name(name) is not None and name not in active_mcp_tools
        ]
        return {
            **agent.model_dump(mode="json"),
            "stale_tools": stale_tools,
        }

    async def get_capabilities(self, user_id: int) -> dict[str, Any]:
        mcp_servers = await self.store.list_mcp_servers(user_id, include_deleted=False)
        subagents = await self.store.list_subagents(user_id, include_deleted=False)
        custom_count = sum(1 for item in subagents if not item.is_builtin_override)
        return {
            "web_research_enabled": self.web_research_provider is not None,
            "web_research_provider": (
                self.settings.web_research_provider
                if self.web_research_provider is not None
                else "off"
            ),
            "max_mcp_servers": MAX_MCP_SERVERS_PER_USER,
            "max_custom_subagents": MAX_CUSTOM_SUBAGENTS_PER_USER,
            "mcp_server_count": len(mcp_servers),
            "custom_subagent_count": custom_count,
        }

    async def get_grouped_tools(self, user_id: int) -> dict[str, Any]:
        capabilities = await self.get_capabilities(user_id)
        servers = await self.store.list_mcp_servers(user_id, include_deleted=False)

        external_groups: list[dict[str, Any]] = []
        selectable_mcp: list[dict[str, Any]] = []
        active_mcp_names: set[str] = set()

        for server in servers:
            if not server.enabled or server.deleted_at is not None:
                continue
            group_tools: list[dict[str, Any]] = []
            for tool in server.discovered_tools:
                if tool.name not in server.enabled_tool_names or not tool.read_only_allowed:
                    continue
                allowed, _ = classify_mcp_tool_readonly(tool.name, tool.annotations)
                if not allowed:
                    continue
                full_name = make_external_mcp_tool_name(server.name, tool.name)
                active_mcp_names.add(full_name)
                item = {
                    "full_name": full_name,
                    "name": tool.name,
                    "description": tool.description,
                }
                group_tools.append(item)
                selectable_mcp.append(
                    {
                        **item,
                        "server_name": server.name,
                        "server_display_name": server.display_name,
                    }
                )
            if group_tools:
                external_groups.append(
                    {
                        "server_id": str(server.id),
                        "name": server.name,
                        "display_name": server.display_name,
                        "tools": group_tools,
                    }
                )

        effective_subagents = await list_effective_subagents(
            user_id, self.store, include_deleted=False
        )
        subagent_items = [
            self._serialize_subagent(agent, active_mcp_tools=active_mcp_names)
            for agent in effective_subagents
        ]

        builtin_selectable = [
            {
                "name": name,
                "label": _BUILTIN_READ_TOOL_LABELS.get(name, (name, "只读工具"))[0],
                "group": _BUILTIN_READ_TOOL_LABELS.get(name, (name, "只读工具"))[1],
            }
            for name in sorted(ALLOWED_SUBAGENT_BUILTIN_READ_TOOLS)
        ]

        return {
            "web_research": {
                "enabled": capabilities["web_research_enabled"],
                "provider": capabilities["web_research_provider"],
                "modes": ["off", "search", "deep_research"],
                "tools": [
                    {
                        "name": "web_search",
                        "label": "联网搜索",
                        "description": "快速检索外部菜品、食材及配料网页资料（标为未核验）",
                    },
                    {
                        "name": "deep_research",
                        "label": "深度研究",
                        "description": "多子查询综合检索与专题对比（标为未核验）",
                    },
                ],
            },
            "external_mcp": external_groups,
            "subagents": subagent_items,
            "selectable_subagent_tools": {
                "builtin": builtin_selectable,
                "external_mcp": selectable_mcp,
            },
        }

    async def list_mcp_servers(
        self, user_id: int, *, include_deleted: bool = False
    ) -> list[CustomMCPServerView]:
        servers = await self.store.list_mcp_servers(user_id, include_deleted=include_deleted)
        return [server.to_public_view() for server in servers]

    async def create_mcp_server(
        self,
        user_id: int,
        *,
        name: str,
        display_name: str,
        endpoint: str,
        auth_header_name: str | None = None,
        auth_token: str | None = None,
        timeout_seconds: float = 8.0,
        enabled: bool = True,
    ) -> CustomMCPServerView:
        normalized_endpoint = await validate_mcp_endpoint(
            endpoint,
            production=self._is_production,
            allowlist_hosts=self.settings.external_mcp_allowlist,
            dns_resolver=self.external_mcp_client._dns_resolver,
        )
        cleaned_header = auth_header_name.strip() if auth_header_name else None
        cleaned_token = auth_token.strip() if auth_token else None
        if bool(cleaned_header) != bool(cleaned_token):
            raise ExtensionsValidationError("鉴权 Header 名称与 Token 必须同时填写或同时留空。")

        ciphertext: str | None = None
        masked: str | None = None
        if cleaned_header and cleaned_token:
            ciphertext = self.secret_box.encrypt(cleaned_token)
            masked = self.secret_box.mask_secret(cleaned_token)

        created = await self.store.create_mcp_server(
            user_id,
            name=name.strip(),
            display_name=sanitise_untrusted_text(display_name, max_chars=80) or name.strip(),
            endpoint=normalized_endpoint,
            auth_header_name=cleaned_header,
            auth_token_ciphertext=ciphertext,
            auth_token_masked=masked,
            timeout_seconds=timeout_seconds,
            enabled=enabled,
        )
        return created.to_public_view()

    async def update_mcp_server(
        self,
        user_id: int,
        server_id: UUID,
        *,
        expected_version: int,
        display_name: str | None = None,
        endpoint: str | None = None,
        timeout_seconds: float | None = None,
        enabled: bool | None = None,
        enabled_tool_names: list[str] | None = None,
        auth_header_name: str | None = None,
        auth_token: str | None = None,
        clear_auth: bool = False,
    ) -> CustomMCPServerView:
        normalized_endpoint: str | None = None
        if endpoint is not None:
            normalized_endpoint = await validate_mcp_endpoint(
                endpoint,
                production=self._is_production,
                allowlist_hosts=self.settings.external_mcp_allowlist,
                dns_resolver=self.external_mcp_client._dns_resolver,
            )

        cleaned_header = auth_header_name.strip() if auth_header_name is not None else None
        cleaned_token = auth_token.strip() if auth_token is not None else None

        update_auth = False
        new_header: str | None = None
        new_cipher: str | None = None
        new_masked: str | None = None

        if clear_auth:
            update_auth = True
        elif cleaned_token:
            existing = await self.store.get_mcp_server(user_id, server_id)
            if existing is None or existing.deleted_at is not None:
                raise ExtensionsNotFoundError("Custom MCP server not found")
            effective_header = cleaned_header or existing.auth_header_name
            if not effective_header:
                raise ExtensionsValidationError("填写新 Token 时必须同时提供鉴权 Header 名称。")
            update_auth = True
            new_header = effective_header
            new_cipher = self.secret_box.encrypt(cleaned_token)
            new_masked = self.secret_box.mask_secret(cleaned_token)
        elif cleaned_header is not None:
            existing = await self.store.get_mcp_server(user_id, server_id)
            if existing is None or existing.deleted_at is not None:
                raise ExtensionsNotFoundError("Custom MCP server not found")
            if not cleaned_header:
                if existing.auth_token_ciphertext is not None:
                    raise ExtensionsValidationError(
                        "请勾选清除鉴权以移除现有 Header 与 Token。"
                    )
            elif existing.auth_token_ciphertext is not None:
                update_auth = True
                new_header = cleaned_header
                new_cipher = existing.auth_token_ciphertext
                new_masked = existing.auth_token_masked
            elif cleaned_header != existing.auth_header_name:
                raise ExtensionsValidationError("设置鉴权 Header 时必须填写对应的 Token。")

        cleaned_display = (
            sanitise_untrusted_text(display_name, max_chars=80)
            if display_name is not None
            else None
        )
        updated = await self.store.update_mcp_server(
            user_id,
            server_id,
            expected_version=expected_version,
            display_name=cleaned_display,
            endpoint=normalized_endpoint,
            timeout_seconds=timeout_seconds,
            enabled=enabled,
            enabled_tool_names=enabled_tool_names,
            auth_header_name=new_header,
            auth_token_ciphertext=new_cipher,
            auth_token_masked=new_masked,
            update_auth=update_auth,
        )
        return updated.to_public_view()

    async def soft_delete_mcp_server(
        self, user_id: int, server_id: UUID, *, expected_version: int | None = None
    ) -> CustomMCPServerView:
        deleted = await self.store.soft_delete_mcp_server(
            user_id, server_id, expected_version=expected_version
        )
        return deleted.to_public_view()

    async def restore_mcp_server(self, user_id: int, server_id: UUID) -> CustomMCPServerView:
        restored = await self.store.restore_mcp_server(user_id, server_id)
        return restored.to_public_view()

    async def test_mcp_server(self, user_id: int, server_id: UUID) -> dict[str, Any]:
        server = await self.store.get_mcp_server(user_id, server_id)
        if server is None or server.deleted_at is not None:
            raise ExtensionsNotFoundError("Custom MCP server not found")
        result = await self.external_mcp_client.discover(
            server,
            secret_box=self.secret_box,
            production=self._is_production,
            allowlist_hosts=self.settings.external_mcp_allowlist,
        )
        updated = await self.store.save_mcp_discovery(
            user_id,
            server_id,
            discovered_tools=result.discovered_tools,
            test_status=result.status,
            test_error=result.message if result.status not in {"ok", "empty"} else None,
            tested_at=result.tested_at,
        )
        return {
            "test": result.model_dump(mode="json"),
            "server": updated.to_public_view().model_dump(mode="json"),
        }

    async def test_draft_mcp_server(
        self,
        user_id: int,
        *,
        endpoint: str,
        auth_header_name: str | None = None,
        auth_token: str | None = None,
        timeout_seconds: float = 8.0,
        server_id: UUID | None = None,
    ) -> MCPConnectionTestResult:
        cleaned_header = auth_header_name.strip() if auth_header_name else None
        cleaned_token = auth_token.strip() if auth_token else None

        ciphertext: str | None = None
        masked: str | None = None
        if cleaned_header and cleaned_token:
            ciphertext = self.secret_box.encrypt(cleaned_token)
            masked = self.secret_box.mask_secret(cleaned_token)
        elif cleaned_token and not cleaned_header:
            raise ExtensionsValidationError("填写 Token 时必须同时填写鉴权 Header 名称。")
        elif server_id is not None and not cleaned_token:
            existing = await self.store.get_mcp_server(user_id, server_id)
            if existing is None or existing.deleted_at is not None:
                raise ExtensionsNotFoundError("Custom MCP server not found")
            if existing.auth_token_ciphertext is not None:
                effective_header = cleaned_header or existing.auth_header_name
                if effective_header:
                    cleaned_header = effective_header
                    ciphertext = existing.auth_token_ciphertext
                    masked = existing.auth_token_masked
            elif cleaned_header:
                raise ExtensionsValidationError("未提供 Token 时不能仅发送鉴权 Header 名称。")
        elif cleaned_header and not cleaned_token:
            raise ExtensionsValidationError("鉴权 Header 名称与 Token 必须同时填写或同时留空。")

        now = datetime.now(UTC)
        ephemeral = CustomMCPServer(
            id=server_id or uuid4(),
            user_id=user_id,
            name="draft_probe",
            display_name="Draft Probe",
            endpoint=endpoint.strip(),
            auth_header_name=cleaned_header,
            auth_token_ciphertext=ciphertext,
            auth_token_masked=masked,
            timeout_seconds=timeout_seconds,
            enabled=True,
            version=1,
            created_at=now,
            updated_at=now,
        )
        return await self.external_mcp_client.discover(
            ephemeral,
            secret_box=self.secret_box,
            production=self._is_production,
            allowlist_hosts=self.settings.external_mcp_allowlist,
        )

    async def _validate_allowed_tools_for_user(
        self, user_id: int, allowed_tools: list[str]
    ) -> list[str]:
        active_mcp = await self._active_mcp_tool_names(user_id)
        cleaned: list[str] = []
        for tool_name in allowed_tools:
            if tool_name in ALLOWED_SUBAGENT_BUILTIN_READ_TOOLS:
                cleaned.append(tool_name)
                continue
            parsed = parse_external_mcp_tool_name(tool_name)
            if parsed is not None:
                if tool_name not in active_mcp:
                    raise ExtensionsValidationError(
                        f"外部 MCP 工具 '{tool_name}' 未发现、已禁用或未通过只读门禁。"
                    )
                cleaned.append(tool_name)
                continue
            raise ExtensionsValidationError(f"只读专家子代理禁止绑定工具 '{tool_name}'。")
        return list(dict.fromkeys(cleaned))

    async def list_subagents(
        self, user_id: int, *, include_deleted: bool = False
    ) -> list[dict[str, Any]]:
        active_mcp = await self._active_mcp_tool_names(user_id)
        effective = await list_effective_subagents(
            user_id, self.store, include_deleted=include_deleted
        )
        return [
            self._serialize_subagent(agent, active_mcp_tools=active_mcp) for agent in effective
        ]

    async def create_subagent(
        self,
        user_id: int,
        *,
        name: str,
        display_name: str,
        description: str,
        system_prompt: str,
        allowed_tools: list[str],
        max_steps: int = 4,
        enabled: bool = True,
    ) -> dict[str, Any]:
        cleaned_name = name.strip()
        if is_builtin_subagent(cleaned_name):
            raise ExtensionsConflictError(f"内置子代理标识 '{cleaned_name}' 不可占用。")
        validated_prompt = validate_subagent_system_prompt(system_prompt)
        validated_tools = await self._validate_allowed_tools_for_user(user_id, allowed_tools)
        created = await self.store.create_subagent(
            user_id,
            name=cleaned_name,
            display_name=sanitise_untrusted_text(display_name, max_chars=64) or cleaned_name,
            description=sanitise_untrusted_text(description, max_chars=400),
            system_prompt=validated_prompt,
            allowed_tools=validated_tools,
            max_steps=max_steps,
            enabled=enabled,
        )
        active_mcp = await self._active_mcp_tool_names(user_id)
        return self._serialize_subagent(
            EffectiveSubagent(
                id=created.id,
                name=created.name,
                display_name=created.display_name,
                description=created.description,
                system_prompt=created.system_prompt,
                allowed_tools=list(created.allowed_tools),
                max_steps=created.max_steps,
                enabled=created.enabled,
                builtin=False,
                version=created.version,
                deleted_at=created.deleted_at,
            ),
            active_mcp_tools=active_mcp,
        )

    async def update_subagent(
        self,
        user_id: int,
        name: str,
        *,
        expected_version: int,
        display_name: str | None = None,
        description: str | None = None,
        system_prompt: str | None = None,
        allowed_tools: list[str] | None = None,
        max_steps: int | None = None,
        enabled: bool | None = None,
    ) -> dict[str, Any]:
        if is_builtin_subagent(name):
            raise ExtensionsValidationError("内置专家子代理不可修改定义，仅支持启停。")
        validated_prompt = (
            validate_subagent_system_prompt(system_prompt)
            if system_prompt is not None
            else None
        )
        validated_tools = (
            await self._validate_allowed_tools_for_user(user_id, allowed_tools)
            if allowed_tools is not None
            else None
        )
        cleaned_display = (
            sanitise_untrusted_text(display_name, max_chars=64)
            if display_name is not None
            else None
        )
        cleaned_description = (
            sanitise_untrusted_text(description, max_chars=400)
            if description is not None
            else None
        )
        updated = await self.store.update_subagent(
            user_id,
            name,
            expected_version=expected_version,
            display_name=cleaned_display,
            description=cleaned_description,
            system_prompt=validated_prompt,
            allowed_tools=validated_tools,
            max_steps=max_steps,
            enabled=enabled,
        )
        active_mcp = await self._active_mcp_tool_names(user_id)
        return self._serialize_subagent(
            EffectiveSubagent(
                id=updated.id,
                name=updated.name,
                display_name=updated.display_name,
                description=updated.description,
                system_prompt=updated.system_prompt,
                allowed_tools=list(updated.allowed_tools),
                max_steps=updated.max_steps,
                enabled=updated.enabled,
                builtin=False,
                version=updated.version,
                deleted_at=updated.deleted_at,
            ),
            active_mcp_tools=active_mcp,
        )

    async def toggle_subagent(self, user_id: int, name: str, *, enabled: bool) -> dict[str, Any]:
        effective = await list_effective_subagents(user_id, self.store, include_deleted=False)
        target = next((item for item in effective if item.name == name), None)
        if target is None:
            raise ExtensionsNotFoundError(f"Subagent '{name}' not found")
        saved = await self.store.set_subagent_enabled(
            user_id,
            name,
            enabled=enabled,
            is_builtin_override=target.builtin,
            display_name=target.display_name,
            description=target.description,
            system_prompt=target.system_prompt,
            allowed_tools=list(target.allowed_tools),
            max_steps=target.max_steps,
        )
        active_mcp = await self._active_mcp_tool_names(user_id)
        if target.builtin:
            return self._serialize_subagent(
                EffectiveSubagent(
                    id=saved.id,
                    name=target.name,
                    display_name=target.display_name,
                    description=target.description,
                    system_prompt=target.system_prompt,
                    allowed_tools=list(target.allowed_tools),
                    max_steps=target.max_steps,
                    enabled=saved.enabled,
                    builtin=True,
                    version=saved.version,
                    deleted_at=None,
                ),
                active_mcp_tools=active_mcp,
            )
        return self._serialize_subagent(
            EffectiveSubagent(
                id=saved.id,
                name=saved.name,
                display_name=saved.display_name,
                description=saved.description,
                system_prompt=saved.system_prompt,
                allowed_tools=list(saved.allowed_tools),
                max_steps=saved.max_steps,
                enabled=saved.enabled,
                builtin=False,
                version=saved.version,
                deleted_at=saved.deleted_at,
            ),
            active_mcp_tools=active_mcp,
        )

    async def soft_delete_subagent(
        self, user_id: int, name: str, *, expected_version: int | None = None
    ) -> dict[str, Any]:
        if is_builtin_subagent(name):
            raise ExtensionsValidationError("内置专家子代理不可删除，只能停用。")
        deleted = await self.store.soft_delete_subagent(
            user_id, name, expected_version=expected_version
        )
        active_mcp = await self._active_mcp_tool_names(user_id)
        return self._serialize_subagent(
            EffectiveSubagent(
                id=deleted.id,
                name=deleted.name,
                display_name=deleted.display_name,
                description=deleted.description,
                system_prompt=deleted.system_prompt,
                allowed_tools=list(deleted.allowed_tools),
                max_steps=deleted.max_steps,
                enabled=deleted.enabled,
                builtin=False,
                version=deleted.version,
                deleted_at=deleted.deleted_at,
            ),
            active_mcp_tools=active_mcp,
        )

    async def restore_subagent(self, user_id: int, name: str) -> dict[str, Any]:
        if is_builtin_subagent(name):
            raise ExtensionsValidationError("内置专家子代理无需恢复。")
        restored = await self.store.restore_subagent(user_id, name)
        active_mcp = await self._active_mcp_tool_names(user_id)
        return self._serialize_subagent(
            EffectiveSubagent(
                id=restored.id,
                name=restored.name,
                display_name=restored.display_name,
                description=restored.description,
                system_prompt=restored.system_prompt,
                allowed_tools=list(restored.allowed_tools),
                max_steps=restored.max_steps,
                enabled=restored.enabled,
                builtin=False,
                version=restored.version,
                deleted_at=restored.deleted_at,
            ),
            active_mcp_tools=active_mcp,
        )
