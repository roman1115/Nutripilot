"""In-memory and PostgreSQL repositories for user-scoped custom MCP servers and subagents."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol
from uuid import UUID, uuid4

from nutripilot.domain.extensions import (
    MAX_CUSTOM_SUBAGENTS_PER_USER,
    MAX_DISCOVERED_TOOLS_PER_SERVER,
    MAX_MCP_SERVERS_PER_USER,
    SOFT_DELETE_RETENTION_DAYS,
    CustomMCPServer,
    DiscoveredMCPTool,
    MCPTestStatus,
    UserSubagentConfig,
    validate_subagent_system_prompt,
)


class ExtensionsError(ValueError):
    """Base domain/storage error for user extensions."""


class ExtensionsNotFoundError(ExtensionsError):
    """Raised when a target MCP server or subagent does not exist for the user."""


class ExtensionsConflictError(ExtensionsError):
    """Raised on duplicate names or optimistic locking version mismatches."""


class ExtensionsValidationError(ExtensionsError):
    """Raised when user limits or read-only tool invariants are violated."""


class ExtensionsStore(Protocol):
    async def list_mcp_servers(
        self, user_id: int, *, include_deleted: bool = False
    ) -> list[CustomMCPServer]: ...

    async def get_mcp_server(self, user_id: int, server_id: UUID) -> CustomMCPServer | None: ...

    async def get_mcp_server_by_name(self, user_id: int, name: str) -> CustomMCPServer | None: ...

    async def create_mcp_server(
        self,
        user_id: int,
        *,
        name: str,
        display_name: str,
        endpoint: str,
        auth_header_name: str | None = None,
        auth_token_ciphertext: str | None = None,
        auth_token_masked: str | None = None,
        timeout_seconds: float = 8.0,
        enabled: bool = True,
        server_id: UUID | None = None,
    ) -> CustomMCPServer: ...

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
        auth_token_ciphertext: str | None = None,
        auth_token_masked: str | None = None,
        update_auth: bool = False,
    ) -> CustomMCPServer: ...

    async def save_mcp_discovery(
        self,
        user_id: int,
        server_id: UUID,
        *,
        discovered_tools: list[DiscoveredMCPTool],
        test_status: MCPTestStatus,
        test_error: str | None,
        tested_at: datetime,
    ) -> CustomMCPServer: ...

    async def soft_delete_mcp_server(
        self, user_id: int, server_id: UUID, *, expected_version: int | None = None
    ) -> CustomMCPServer: ...

    async def restore_mcp_server(self, user_id: int, server_id: UUID) -> CustomMCPServer: ...

    async def purge_mcp_servers(self, user_id: int, server_ids: list[UUID]) -> list[UUID]: ...

    async def list_expired_deleted_mcp_servers(
        self, user_id: int, now: datetime
    ) -> list[CustomMCPServer]: ...

    async def list_subagents(
        self, user_id: int, *, include_deleted: bool = False
    ) -> list[UserSubagentConfig]: ...

    async def get_subagent(self, user_id: int, name: str) -> UserSubagentConfig | None: ...

    async def get_subagent_by_id(
        self, user_id: int, subagent_id: UUID
    ) -> UserSubagentConfig | None: ...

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
        subagent_id: UUID | None = None,
    ) -> UserSubagentConfig: ...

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
    ) -> UserSubagentConfig: ...

    async def set_subagent_enabled(
        self,
        user_id: int,
        name: str,
        *,
        enabled: bool,
        is_builtin_override: bool = False,
        display_name: str = "",
        description: str = "",
        system_prompt: str = "",
        allowed_tools: list[str] | None = None,
        max_steps: int = 4,
    ) -> UserSubagentConfig: ...

    async def soft_delete_subagent(
        self, user_id: int, name: str, *, expected_version: int | None = None
    ) -> UserSubagentConfig: ...

    async def restore_subagent(self, user_id: int, name: str) -> UserSubagentConfig: ...

    async def purge_subagents(self, user_id: int, subagent_ids: list[UUID]) -> list[UUID]: ...

    async def list_expired_deleted_subagents(
        self, user_id: int, now: datetime
    ) -> list[UserSubagentConfig]: ...

    async def list_expired_deleted_users(self, now: datetime) -> list[int]: ...


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _retain_valid_enabled_tools(
    discovered_tools: list[DiscoveredMCPTool], enabled_tool_names: list[str]
) -> list[str]:
    allowed = {tool.name for tool in discovered_tools if tool.read_only_allowed}
    return [name for name in enabled_tool_names if name in allowed]


class MemoryExtensionsStore:
    """Thread/async-safe in-memory store for custom MCP servers and subagents."""

    def __init__(self, *, clock: Callable[[], datetime] = _utcnow) -> None:
        self._clock = clock
        self._lock = asyncio.Lock()
        self._mcp_servers: dict[int, dict[UUID, CustomMCPServer]] = {}
        self._subagents: dict[int, dict[UUID, UserSubagentConfig]] = {}

    async def list_mcp_servers(
        self, user_id: int, *, include_deleted: bool = False
    ) -> list[CustomMCPServer]:
        async with self._lock:
            records = list(self._mcp_servers.get(user_id, {}).values())
        filtered = [
            item for item in records if include_deleted or item.deleted_at is None
        ]
        filtered.sort(key=lambda item: (item.updated_at, str(item.id)), reverse=True)
        return [item.model_copy(deep=True) for item in filtered]

    async def get_mcp_server(self, user_id: int, server_id: UUID) -> CustomMCPServer | None:
        async with self._lock:
            item = self._mcp_servers.get(user_id, {}).get(server_id)
            return item.model_copy(deep=True) if item else None

    async def get_mcp_server_by_name(self, user_id: int, name: str) -> CustomMCPServer | None:
        async with self._lock:
            for item in self._mcp_servers.get(user_id, {}).values():
                if item.name == name and item.deleted_at is None:
                    return item.model_copy(deep=True)
            return None

    async def create_mcp_server(
        self,
        user_id: int,
        *,
        name: str,
        display_name: str,
        endpoint: str,
        auth_header_name: str | None = None,
        auth_token_ciphertext: str | None = None,
        auth_token_masked: str | None = None,
        timeout_seconds: float = 8.0,
        enabled: bool = True,
        server_id: UUID | None = None,
    ) -> CustomMCPServer:
        async with self._lock:
            bucket = self._mcp_servers.setdefault(user_id, {})
            if len(bucket) >= MAX_MCP_SERVERS_PER_USER:
                raise ExtensionsValidationError(
                    f"Maximum {MAX_MCP_SERVERS_PER_USER} custom MCP servers reached"
                )
            if any(item.name == name and item.deleted_at is None for item in bucket.values()):
                raise ExtensionsConflictError(f"MCP server name '{name}' already exists")
            now = self._clock()
            record = CustomMCPServer(
                id=server_id or uuid4(),
                user_id=user_id,
                name=name,
                display_name=display_name,
                endpoint=endpoint,
                auth_header_name=auth_header_name,
                auth_token_ciphertext=auth_token_ciphertext,
                auth_token_masked=auth_token_masked,
                timeout_seconds=timeout_seconds,
                enabled=enabled,
                version=1,
                created_at=now,
                updated_at=now,
            )
            bucket[record.id] = record
            return record.model_copy(deep=True)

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
        auth_token_ciphertext: str | None = None,
        auth_token_masked: str | None = None,
        update_auth: bool = False,
    ) -> CustomMCPServer:
        async with self._lock:
            bucket = self._mcp_servers.get(user_id, {})
            current = bucket.get(server_id)
            if current is None or current.deleted_at is not None:
                raise ExtensionsNotFoundError("Custom MCP server not found")
            if current.version != expected_version:
                raise ExtensionsConflictError("Custom MCP server version conflict")
            updates: dict[str, Any] = {
                "version": current.version + 1,
                "updated_at": self._clock(),
            }
            if display_name is not None:
                updates["display_name"] = display_name
            if endpoint is not None:
                updates["endpoint"] = endpoint
            if timeout_seconds is not None:
                updates["timeout_seconds"] = timeout_seconds
            if enabled is not None:
                updates["enabled"] = enabled
            if enabled_tool_names is not None:
                updates["enabled_tool_names"] = list(dict.fromkeys(enabled_tool_names))
            if update_auth:
                updates["auth_header_name"] = auth_header_name
                updates["auth_token_ciphertext"] = auth_token_ciphertext
                updates["auth_token_masked"] = auth_token_masked
            updated = CustomMCPServer.model_validate({**current.model_dump(), **updates})
            bucket[server_id] = updated
            return updated.model_copy(deep=True)

    async def save_mcp_discovery(
        self,
        user_id: int,
        server_id: UUID,
        *,
        discovered_tools: list[DiscoveredMCPTool],
        test_status: MCPTestStatus,
        test_error: str | None,
        tested_at: datetime,
    ) -> CustomMCPServer:
        async with self._lock:
            bucket = self._mcp_servers.get(user_id, {})
            current = bucket.get(server_id)
            if current is None or current.deleted_at is not None:
                raise ExtensionsNotFoundError("Custom MCP server not found")
            bounded_tools = list(discovered_tools[:MAX_DISCOVERED_TOOLS_PER_SERVER])
            retained_enabled = _retain_valid_enabled_tools(
                bounded_tools, current.enabled_tool_names
            )
            updated = current.model_copy(
                update={
                    "discovered_tools": bounded_tools,
                    "enabled_tool_names": retained_enabled,
                    "last_tested_at": tested_at,
                    "last_test_status": test_status,
                    "last_test_error": test_error[:300] if test_error else None,
                    "version": current.version + 1,
                    "updated_at": self._clock(),
                }
            )
            bucket[server_id] = updated
            return updated.model_copy(deep=True)

    async def soft_delete_mcp_server(
        self, user_id: int, server_id: UUID, *, expected_version: int | None = None
    ) -> CustomMCPServer:
        async with self._lock:
            bucket = self._mcp_servers.get(user_id, {})
            current = bucket.get(server_id)
            if current is None:
                raise ExtensionsNotFoundError("Custom MCP server not found")
            if expected_version is not None and current.version != expected_version:
                raise ExtensionsConflictError("Custom MCP server version conflict")
            if current.deleted_at is not None:
                return current.model_copy(deep=True)
            now = self._clock()
            updated = current.model_copy(
                update={
                    "enabled": False,
                    "deleted_at": now,
                    "updated_at": now,
                    "version": current.version + 1,
                }
            )
            bucket[server_id] = updated
            return updated.model_copy(deep=True)

    async def restore_mcp_server(self, user_id: int, server_id: UUID) -> CustomMCPServer:
        async with self._lock:
            bucket = self._mcp_servers.get(user_id, {})
            current = bucket.get(server_id)
            if current is None or current.deleted_at is None:
                raise ExtensionsNotFoundError("Deleted custom MCP server not found")
            now = self._clock()
            if current.deleted_at + timedelta(days=SOFT_DELETE_RETENTION_DAYS) < now:
                raise ExtensionsValidationError("Custom MCP server restore window expired")
            if any(
                item.id != server_id and item.name == current.name and item.deleted_at is None
                for item in bucket.values()
            ):
                raise ExtensionsConflictError(
                    f"Active MCP server with name '{current.name}' already exists"
                )
            updated = current.model_copy(
                update={
                    "enabled": True,
                    "deleted_at": None,
                    "updated_at": now,
                    "version": current.version + 1,
                }
            )
            bucket[server_id] = updated
            return updated.model_copy(deep=True)

    async def purge_mcp_servers(self, user_id: int, server_ids: list[UUID]) -> list[UUID]:
        async with self._lock:
            bucket = self._mcp_servers.get(user_id, {})
            purged: list[UUID] = []
            for sid in server_ids:
                if sid in bucket:
                    bucket.pop(sid)
                    purged.append(sid)
            return purged

    async def list_expired_deleted_mcp_servers(
        self, user_id: int, now: datetime
    ) -> list[CustomMCPServer]:
        cutoff = now - timedelta(days=SOFT_DELETE_RETENTION_DAYS)
        async with self._lock:
            return [
                item.model_copy(deep=True)
                for item in self._mcp_servers.get(user_id, {}).values()
                if item.deleted_at is not None and item.deleted_at <= cutoff
            ]

    async def list_subagents(
        self, user_id: int, *, include_deleted: bool = False
    ) -> list[UserSubagentConfig]:
        async with self._lock:
            records = list(self._subagents.get(user_id, {}).values())
        filtered = [
            item for item in records if include_deleted or item.deleted_at is None
        ]
        filtered.sort(key=lambda item: (item.updated_at, str(item.id)), reverse=True)
        return [item.model_copy(deep=True) for item in filtered]

    async def get_subagent(self, user_id: int, name: str) -> UserSubagentConfig | None:
        async with self._lock:
            for item in self._subagents.get(user_id, {}).values():
                if item.name == name and item.deleted_at is None:
                    return item.model_copy(deep=True)
            return None

    async def get_subagent_by_id(
        self, user_id: int, subagent_id: UUID
    ) -> UserSubagentConfig | None:
        async with self._lock:
            item = self._subagents.get(user_id, {}).get(subagent_id)
            return item.model_copy(deep=True) if item else None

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
        subagent_id: UUID | None = None,
    ) -> UserSubagentConfig:
        cleaned_prompt = validate_subagent_system_prompt(system_prompt)
        async with self._lock:
            bucket = self._subagents.setdefault(user_id, {})
            custom_count = sum(1 for item in bucket.values() if not item.is_builtin_override)
            if custom_count >= MAX_CUSTOM_SUBAGENTS_PER_USER:
                raise ExtensionsValidationError(
                    f"Maximum {MAX_CUSTOM_SUBAGENTS_PER_USER} custom subagents reached"
                )
            if any(item.name == name and item.deleted_at is None for item in bucket.values()):
                raise ExtensionsConflictError(f"Subagent name '{name}' already exists")
            now = self._clock()
            record = UserSubagentConfig(
                id=subagent_id or uuid4(),
                user_id=user_id,
                name=name,
                display_name=display_name,
                description=description,
                system_prompt=cleaned_prompt,
                allowed_tools=allowed_tools,
                max_steps=max_steps,
                enabled=enabled,
                is_builtin_override=False,
                version=1,
                created_at=now,
                updated_at=now,
            )
            bucket[record.id] = record
            return record.model_copy(deep=True)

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
    ) -> UserSubagentConfig:
        cleaned_prompt = (
            validate_subagent_system_prompt(system_prompt)
            if system_prompt is not None
            else None
        )
        async with self._lock:
            bucket = self._subagents.get(user_id, {})
            current = next(
                (item for item in bucket.values() if item.name == name and item.deleted_at is None),
                None,
            )
            if current is None:
                raise ExtensionsNotFoundError("Subagent not found")
            if current.is_builtin_override:
                raise ExtensionsValidationError("Built-in subagent metadata cannot be modified")
            if current.version != expected_version:
                raise ExtensionsConflictError("Subagent version conflict")
            updates: dict[str, Any] = {
                "version": current.version + 1,
                "updated_at": self._clock(),
            }
            if display_name is not None:
                updates["display_name"] = display_name
            if description is not None:
                updates["description"] = description
            if cleaned_prompt is not None:
                updates["system_prompt"] = cleaned_prompt
            if allowed_tools is not None:
                updates["allowed_tools"] = allowed_tools
            if max_steps is not None:
                updates["max_steps"] = max_steps
            if enabled is not None:
                updates["enabled"] = enabled
            updated = UserSubagentConfig.model_validate({**current.model_dump(), **updates})
            bucket[current.id] = updated
            return updated.model_copy(deep=True)

    async def set_subagent_enabled(
        self,
        user_id: int,
        name: str,
        *,
        enabled: bool,
        is_builtin_override: bool = False,
        display_name: str = "",
        description: str = "",
        system_prompt: str = "",
        allowed_tools: list[str] | None = None,
        max_steps: int = 4,
    ) -> UserSubagentConfig:
        async with self._lock:
            bucket = self._subagents.setdefault(user_id, {})
            current = next(
                (item for item in bucket.values() if item.name == name and item.deleted_at is None),
                None,
            )
            now = self._clock()
            if current is None:
                if not is_builtin_override:
                    raise ExtensionsNotFoundError("Subagent not found")
                record = UserSubagentConfig(
                    id=uuid4(),
                    user_id=user_id,
                    name=name,
                    display_name=display_name or name,
                    description=description or "Built-in subagent override",
                    system_prompt=system_prompt or "Built-in subagent prompt placeholder.",
                    allowed_tools=allowed_tools or [],
                    max_steps=max_steps,
                    enabled=enabled,
                    is_builtin_override=True,
                    version=1,
                    created_at=now,
                    updated_at=now,
                )
                bucket[record.id] = record
                return record.model_copy(deep=True)
            updated = current.model_copy(
                update={
                    "enabled": enabled,
                    "version": current.version + 1,
                    "updated_at": now,
                }
            )
            bucket[current.id] = updated
            return updated.model_copy(deep=True)

    async def soft_delete_subagent(
        self, user_id: int, name: str, *, expected_version: int | None = None
    ) -> UserSubagentConfig:
        async with self._lock:
            bucket = self._subagents.get(user_id, {})
            current = next((item for item in bucket.values() if item.name == name), None)
            if current is None:
                raise ExtensionsNotFoundError("Subagent not found")
            if current.is_builtin_override:
                raise ExtensionsValidationError("Built-in subagent cannot be deleted")
            if expected_version is not None and current.version != expected_version:
                raise ExtensionsConflictError("Subagent version conflict")
            if current.deleted_at is not None:
                return current.model_copy(deep=True)
            now = self._clock()
            updated = current.model_copy(
                update={
                    "enabled": False,
                    "deleted_at": now,
                    "updated_at": now,
                    "version": current.version + 1,
                }
            )
            bucket[current.id] = updated
            return updated.model_copy(deep=True)

    async def restore_subagent(self, user_id: int, name: str) -> UserSubagentConfig:
        async with self._lock:
            bucket = self._subagents.get(user_id, {})
            current = next(
                (
                    item
                    for item in bucket.values()
                    if item.name == name and item.deleted_at is not None
                ),
                None,
            )
            if current is None:
                raise ExtensionsNotFoundError("Deleted subagent not found")
            now = self._clock()
            assert current.deleted_at is not None
            if current.deleted_at + timedelta(days=SOFT_DELETE_RETENTION_DAYS) < now:
                raise ExtensionsValidationError("Subagent restore window expired")
            if any(
                item.id != current.id and item.name == name and item.deleted_at is None
                for item in bucket.values()
            ):
                raise ExtensionsConflictError(f"Active subagent '{name}' already exists")
            updated = current.model_copy(
                update={
                    "enabled": True,
                    "deleted_at": None,
                    "updated_at": now,
                    "version": current.version + 1,
                }
            )
            bucket[current.id] = updated
            return updated.model_copy(deep=True)

    async def purge_subagents(self, user_id: int, subagent_ids: list[UUID]) -> list[UUID]:
        async with self._lock:
            bucket = self._subagents.get(user_id, {})
            purged: list[UUID] = []
            for sid in subagent_ids:
                current = bucket.get(sid)
                if current is not None and not current.is_builtin_override:
                    bucket.pop(sid)
                    purged.append(sid)
            return purged

    async def list_expired_deleted_subagents(
        self, user_id: int, now: datetime
    ) -> list[UserSubagentConfig]:
        cutoff = now - timedelta(days=SOFT_DELETE_RETENTION_DAYS)
        async with self._lock:
            return [
                item.model_copy(deep=True)
                for item in self._subagents.get(user_id, {}).values()
                if not item.is_builtin_override
                and item.deleted_at is not None
                and item.deleted_at <= cutoff
            ]

    async def list_expired_deleted_users(self, now: datetime) -> list[int]:
        cutoff = now - timedelta(days=SOFT_DELETE_RETENTION_DAYS)
        async with self._lock:
            users: set[int] = set()
            for uid, bucket in self._mcp_servers.items():
                if any(
                    item.deleted_at is not None and item.deleted_at <= cutoff
                    for item in bucket.values()
                ):
                    users.add(uid)
            for uid, sub_bucket in self._subagents.items():
                if any(
                    not item.is_builtin_override
                    and item.deleted_at is not None
                    and item.deleted_at <= cutoff
                    for item in sub_bucket.values()
                ):
                    users.add(uid)
            return sorted(users)


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _json_load(value: Any) -> Any:
    if isinstance(value, str):
        return json.loads(value)
    return value


def _mcp_from_row(row: Any) -> CustomMCPServer:
    data = row._mapping
    return CustomMCPServer(
        id=data["id"] if isinstance(data["id"], UUID) else UUID(str(data["id"])),
        user_id=int(data["user_id"]),
        name=str(data["name"]),
        display_name=str(data["display_name"]),
        endpoint=str(data["endpoint"]),
        auth_header_name=data["auth_header_name"],
        auth_token_ciphertext=data["auth_token_ciphertext"],
        auth_token_masked=data["auth_token_masked"],
        access_mode="read_only",
        timeout_seconds=float(data["timeout_seconds"]),
        enabled=bool(data["enabled"]),
        discovered_tools=[
            DiscoveredMCPTool.model_validate(item)
            for item in (_json_load(data["discovered_tools"]) or [])
        ],
        enabled_tool_names=list(_json_load(data["enabled_tool_names"]) or []),
        last_tested_at=data["last_tested_at"],
        last_test_status=data["last_test_status"],
        last_test_error=data["last_test_error"],
        version=int(data["version"]),
        created_at=data["created_at"],
        updated_at=data["updated_at"],
        deleted_at=data["deleted_at"],
    )


def _subagent_from_row(row: Any) -> UserSubagentConfig:
    data = row._mapping
    return UserSubagentConfig(
        id=data["id"] if isinstance(data["id"], UUID) else UUID(str(data["id"])),
        user_id=int(data["user_id"]),
        name=str(data["name"]),
        display_name=str(data["display_name"]),
        description=str(data["description"]),
        system_prompt=str(data["system_prompt"]),
        allowed_tools=list(_json_load(data["allowed_tools"]) or []),
        max_steps=int(data["max_steps"]),
        enabled=bool(data["enabled"]),
        is_builtin_override=bool(data["is_builtin_override"]),
        version=int(data["version"]),
        created_at=data["created_at"],
        updated_at=data["updated_at"],
        deleted_at=data["deleted_at"],
    )


class PostgresExtensionsStore:
    """PostgreSQL authoritative repository for user-scoped custom MCP servers and subagents."""

    def __init__(self, engine: Any, *, clock: Callable[[], datetime] = _utcnow) -> None:
        self.engine = engine
        self._clock = clock

    async def initialize(self) -> None:
        from sqlalchemy import text

        from nutripilot.infrastructure.extensions_schema import EXTENSIONS_TABLES_PG_SCHEMA

        async with self.engine.begin() as connection:
            await connection.execute(text("SELECT pg_advisory_xact_lock(1878765103)"))
            for statement in EXTENSIONS_TABLES_PG_SCHEMA:
                await connection.execute(text(statement))

    async def list_mcp_servers(
        self, user_id: int, *, include_deleted: bool = False
    ) -> list[CustomMCPServer]:
        from sqlalchemy import text

        clause = "" if include_deleted else "AND deleted_at IS NULL"
        async with self.engine.connect() as connection:
            result = await connection.execute(
                text(
                    f"""
                    SELECT * FROM user_mcp_servers
                    WHERE user_id = :user_id {clause}
                    ORDER BY updated_at DESC, id DESC
                    """
                ),
                {"user_id": user_id},
            )
            return [_mcp_from_row(row) for row in result]

    async def get_mcp_server(self, user_id: int, server_id: UUID) -> CustomMCPServer | None:
        from sqlalchemy import text

        async with self.engine.connect() as connection:
            row = (
                await connection.execute(
                    text(
                        "SELECT * FROM user_mcp_servers "
                        "WHERE user_id = :user_id AND id = :id"
                    ),
                    {"user_id": user_id, "id": server_id},
                )
            ).first()
            return _mcp_from_row(row) if row is not None else None

    async def get_mcp_server_by_name(self, user_id: int, name: str) -> CustomMCPServer | None:
        from sqlalchemy import text

        async with self.engine.connect() as connection:
            row = (
                await connection.execute(
                    text(
                        "SELECT * FROM user_mcp_servers "
                        "WHERE user_id = :user_id AND name = :name AND deleted_at IS NULL"
                    ),
                    {"user_id": user_id, "name": name},
                )
            ).first()
            return _mcp_from_row(row) if row is not None else None

    async def create_mcp_server(
        self,
        user_id: int,
        *,
        name: str,
        display_name: str,
        endpoint: str,
        auth_header_name: str | None = None,
        auth_token_ciphertext: str | None = None,
        auth_token_masked: str | None = None,
        timeout_seconds: float = 8.0,
        enabled: bool = True,
        server_id: UUID | None = None,
    ) -> CustomMCPServer:
        from sqlalchemy import text
        from sqlalchemy.exc import IntegrityError

        now = self._clock()
        candidate = CustomMCPServer(
            id=server_id or uuid4(),
            user_id=user_id,
            name=name,
            display_name=display_name,
            endpoint=endpoint,
            auth_header_name=auth_header_name,
            auth_token_ciphertext=auth_token_ciphertext,
            auth_token_masked=auth_token_masked,
            timeout_seconds=timeout_seconds,
            enabled=enabled,
            version=1,
            created_at=now,
            updated_at=now,
        )
        try:
            async with self.engine.begin() as connection:
                count_row = (
                    await connection.execute(
                        text("SELECT COUNT(*) FROM user_mcp_servers WHERE user_id = :user_id"),
                        {"user_id": user_id},
                    )
                ).scalar_one()
                if int(count_row) >= MAX_MCP_SERVERS_PER_USER:
                    raise ExtensionsValidationError(
                        f"Maximum {MAX_MCP_SERVERS_PER_USER} custom MCP servers reached"
                    )
                row = (
                    await connection.execute(
                        text(
                            """
                            INSERT INTO user_mcp_servers (
                              id, user_id, name, display_name, endpoint,
                              auth_header_name, auth_token_ciphertext, auth_token_masked,
                              access_mode, timeout_seconds, enabled,
                              discovered_tools, enabled_tool_names,
                              version, created_at, updated_at
                            )
                            VALUES (
                              :id, :user_id, :name, :display_name, :endpoint,
                              :auth_header_name, :auth_token_ciphertext, :auth_token_masked,
                              'read_only', :timeout_seconds, :enabled,
                              '[]'::jsonb, '[]'::jsonb,
                              1, :now, :now
                            )
                            RETURNING *
                            """
                        ),
                        {
                            "id": candidate.id,
                            "user_id": user_id,
                            "name": candidate.name,
                            "display_name": candidate.display_name,
                            "endpoint": candidate.endpoint,
                            "auth_header_name": candidate.auth_header_name,
                            "auth_token_ciphertext": candidate.auth_token_ciphertext,
                            "auth_token_masked": candidate.auth_token_masked,
                            "timeout_seconds": candidate.timeout_seconds,
                            "enabled": candidate.enabled,
                            "now": now,
                        },
                    )
                ).first()
                assert row is not None
                return _mcp_from_row(row)
        except IntegrityError as exc:
            raise ExtensionsConflictError(f"MCP server name '{name}' already exists") from exc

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
        auth_token_ciphertext: str | None = None,
        auth_token_masked: str | None = None,
        update_auth: bool = False,
    ) -> CustomMCPServer:
        from sqlalchemy import text

        async with self.engine.begin() as connection:
            row = (
                await connection.execute(
                    text(
                        "SELECT * FROM user_mcp_servers "
                        "WHERE user_id = :user_id AND id = :id FOR UPDATE"
                    ),
                    {"user_id": user_id, "id": server_id},
                )
            ).first()
            if row is None:
                raise ExtensionsNotFoundError("Custom MCP server not found")
            current = _mcp_from_row(row)
            if current.deleted_at is not None:
                raise ExtensionsNotFoundError("Custom MCP server not found")
            if current.version != expected_version:
                raise ExtensionsConflictError("Custom MCP server version conflict")
            now = self._clock()
            updates: dict[str, Any] = {
                "version": current.version + 1,
                "updated_at": now,
            }
            if display_name is not None:
                updates["display_name"] = display_name
            if endpoint is not None:
                updates["endpoint"] = endpoint
            if timeout_seconds is not None:
                updates["timeout_seconds"] = timeout_seconds
            if enabled is not None:
                updates["enabled"] = enabled
            if enabled_tool_names is not None:
                updates["enabled_tool_names"] = list(dict.fromkeys(enabled_tool_names))
            if update_auth:
                updates["auth_header_name"] = auth_header_name
                updates["auth_token_ciphertext"] = auth_token_ciphertext
                updates["auth_token_masked"] = auth_token_masked
            validated = CustomMCPServer.model_validate({**current.model_dump(), **updates})
            updated_row = (
                await connection.execute(
                    text(
                        """
                        UPDATE user_mcp_servers
                        SET display_name = :display_name,
                            endpoint = :endpoint,
                            timeout_seconds = :timeout_seconds,
                            enabled = :enabled,
                            enabled_tool_names = CAST(:enabled_tool_names AS JSONB),
                            auth_header_name = :auth_header_name,
                            auth_token_ciphertext = :auth_token_ciphertext,
                            auth_token_masked = :auth_token_masked,
                            version = :version,
                            updated_at = :updated_at
                        WHERE user_id = :user_id AND id = :id
                        RETURNING *
                        """
                    ),
                    {
                        "user_id": user_id,
                        "id": server_id,
                        "display_name": validated.display_name,
                        "endpoint": validated.endpoint,
                        "timeout_seconds": validated.timeout_seconds,
                        "enabled": validated.enabled,
                        "enabled_tool_names": _json_dumps(validated.enabled_tool_names),
                        "auth_header_name": validated.auth_header_name,
                        "auth_token_ciphertext": validated.auth_token_ciphertext,
                        "auth_token_masked": validated.auth_token_masked,
                        "version": validated.version,
                        "updated_at": now,
                    },
                )
            ).first()
            assert updated_row is not None
            return _mcp_from_row(updated_row)

    async def save_mcp_discovery(
        self,
        user_id: int,
        server_id: UUID,
        *,
        discovered_tools: list[DiscoveredMCPTool],
        test_status: MCPTestStatus,
        test_error: str | None,
        tested_at: datetime,
    ) -> CustomMCPServer:
        from sqlalchemy import text

        async with self.engine.begin() as connection:
            row = (
                await connection.execute(
                    text(
                        "SELECT * FROM user_mcp_servers "
                        "WHERE user_id = :user_id AND id = :id FOR UPDATE"
                    ),
                    {"user_id": user_id, "id": server_id},
                )
            ).first()
            if row is None:
                raise ExtensionsNotFoundError("Custom MCP server not found")
            current = _mcp_from_row(row)
            if current.deleted_at is not None:
                raise ExtensionsNotFoundError("Custom MCP server not found")
            bounded_tools = list(discovered_tools[:MAX_DISCOVERED_TOOLS_PER_SERVER])
            retained = _retain_valid_enabled_tools(bounded_tools, current.enabled_tool_names)
            now = self._clock()
            updated_row = (
                await connection.execute(
                    text(
                        """
                        UPDATE user_mcp_servers
                        SET discovered_tools = CAST(:discovered_tools AS JSONB),
                            enabled_tool_names = CAST(:enabled_tool_names AS JSONB),
                            last_tested_at = :tested_at,
                            last_test_status = :test_status,
                            last_test_error = :test_error,
                            version = version + 1,
                            updated_at = :now
                        WHERE user_id = :user_id AND id = :id
                        RETURNING *
                        """
                    ),
                    {
                        "user_id": user_id,
                        "id": server_id,
                        "discovered_tools": _json_dumps(
                            [tool.model_dump(mode="json") for tool in bounded_tools]
                        ),
                        "enabled_tool_names": _json_dumps(retained),
                        "tested_at": tested_at,
                        "test_status": test_status,
                        "test_error": test_error[:300] if test_error else None,
                        "now": now,
                    },
                )
            ).first()
            assert updated_row is not None
            return _mcp_from_row(updated_row)

    async def soft_delete_mcp_server(
        self, user_id: int, server_id: UUID, *, expected_version: int | None = None
    ) -> CustomMCPServer:
        from sqlalchemy import text

        async with self.engine.begin() as connection:
            row = (
                await connection.execute(
                    text(
                        "SELECT * FROM user_mcp_servers "
                        "WHERE user_id = :user_id AND id = :id FOR UPDATE"
                    ),
                    {"user_id": user_id, "id": server_id},
                )
            ).first()
            if row is None:
                raise ExtensionsNotFoundError("Custom MCP server not found")
            current = _mcp_from_row(row)
            if expected_version is not None and current.version != expected_version:
                raise ExtensionsConflictError("Custom MCP server version conflict")
            if current.deleted_at is not None:
                return current
            now = self._clock()
            updated_row = (
                await connection.execute(
                    text(
                        """
                        UPDATE user_mcp_servers
                        SET enabled = FALSE,
                            deleted_at = :now,
                            updated_at = :now,
                            version = version + 1
                        WHERE user_id = :user_id AND id = :id
                        RETURNING *
                        """
                    ),
                    {"user_id": user_id, "id": server_id, "now": now},
                )
            ).first()
            assert updated_row is not None
            return _mcp_from_row(updated_row)

    async def restore_mcp_server(self, user_id: int, server_id: UUID) -> CustomMCPServer:
        from sqlalchemy import text
        from sqlalchemy.exc import IntegrityError

        try:
            async with self.engine.begin() as connection:
                row = (
                    await connection.execute(
                        text(
                            "SELECT * FROM user_mcp_servers "
                            "WHERE user_id = :user_id AND id = :id FOR UPDATE"
                        ),
                        {"user_id": user_id, "id": server_id},
                    )
                ).first()
                if row is None:
                    raise ExtensionsNotFoundError("Deleted custom MCP server not found")
                current = _mcp_from_row(row)
                if current.deleted_at is None:
                    raise ExtensionsNotFoundError("Deleted custom MCP server not found")
                now = self._clock()
                if current.deleted_at + timedelta(days=SOFT_DELETE_RETENTION_DAYS) < now:
                    raise ExtensionsValidationError("Custom MCP server restore window expired")
                updated_row = (
                    await connection.execute(
                        text(
                            """
                            UPDATE user_mcp_servers
                            SET enabled = TRUE,
                                deleted_at = NULL,
                                updated_at = :now,
                                version = version + 1
                            WHERE user_id = :user_id AND id = :id
                            RETURNING *
                            """
                        ),
                        {"user_id": user_id, "id": server_id, "now": now},
                    )
                ).first()
                assert updated_row is not None
                return _mcp_from_row(updated_row)
        except IntegrityError as exc:
            raise ExtensionsConflictError(
                "Active MCP server with same name already exists"
            ) from exc

    async def purge_mcp_servers(self, user_id: int, server_ids: list[UUID]) -> list[UUID]:
        from sqlalchemy import text

        if not server_ids:
            return []
        async with self.engine.begin() as connection:
            rows = (
                await connection.execute(
                    text(
                        "DELETE FROM user_mcp_servers "
                        "WHERE user_id = :user_id AND id = ANY(:ids) RETURNING id"
                    ),
                    {"user_id": user_id, "ids": server_ids},
                )
            ).all()
            return [row[0] if isinstance(row[0], UUID) else UUID(str(row[0])) for row in rows]

    async def list_expired_deleted_mcp_servers(
        self, user_id: int, now: datetime
    ) -> list[CustomMCPServer]:
        from sqlalchemy import text

        cutoff = now - timedelta(days=SOFT_DELETE_RETENTION_DAYS)
        async with self.engine.connect() as connection:
            result = await connection.execute(
                text(
                    "SELECT * FROM user_mcp_servers "
                    "WHERE user_id = :user_id AND deleted_at IS NOT NULL AND deleted_at <= :cutoff"
                ),
                {"user_id": user_id, "cutoff": cutoff},
            )
            return [_mcp_from_row(row) for row in result]

    async def list_subagents(
        self, user_id: int, *, include_deleted: bool = False
    ) -> list[UserSubagentConfig]:
        from sqlalchemy import text

        clause = "" if include_deleted else "AND deleted_at IS NULL"
        async with self.engine.connect() as connection:
            result = await connection.execute(
                text(
                    f"""
                    SELECT * FROM user_subagents
                    WHERE user_id = :user_id {clause}
                    ORDER BY updated_at DESC, id DESC
                    """
                ),
                {"user_id": user_id},
            )
            return [_subagent_from_row(row) for row in result]

    async def get_subagent(self, user_id: int, name: str) -> UserSubagentConfig | None:
        from sqlalchemy import text

        async with self.engine.connect() as connection:
            row = (
                await connection.execute(
                    text(
                        "SELECT * FROM user_subagents "
                        "WHERE user_id = :user_id AND name = :name AND deleted_at IS NULL"
                    ),
                    {"user_id": user_id, "name": name},
                )
            ).first()
            return _subagent_from_row(row) if row is not None else None

    async def get_subagent_by_id(
        self, user_id: int, subagent_id: UUID
    ) -> UserSubagentConfig | None:
        from sqlalchemy import text

        async with self.engine.connect() as connection:
            row = (
                await connection.execute(
                    text(
                        "SELECT * FROM user_subagents WHERE user_id = :user_id AND id = :id"
                    ),
                    {"user_id": user_id, "id": subagent_id},
                )
            ).first()
            return _subagent_from_row(row) if row is not None else None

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
        subagent_id: UUID | None = None,
    ) -> UserSubagentConfig:
        from sqlalchemy import text
        from sqlalchemy.exc import IntegrityError

        cleaned_prompt = validate_subagent_system_prompt(system_prompt)
        now = self._clock()
        candidate = UserSubagentConfig(
            id=subagent_id or uuid4(),
            user_id=user_id,
            name=name,
            display_name=display_name,
            description=description,
            system_prompt=cleaned_prompt,
            allowed_tools=allowed_tools,
            max_steps=max_steps,
            enabled=enabled,
            is_builtin_override=False,
            version=1,
            created_at=now,
            updated_at=now,
        )
        try:
            async with self.engine.begin() as connection:
                count_row = (
                    await connection.execute(
                        text(
                            "SELECT COUNT(*) FROM user_subagents "
                            "WHERE user_id = :user_id AND is_builtin_override = FALSE"
                        ),
                        {"user_id": user_id},
                    )
                ).scalar_one()
                if int(count_row) >= MAX_CUSTOM_SUBAGENTS_PER_USER:
                    raise ExtensionsValidationError(
                        f"Maximum {MAX_CUSTOM_SUBAGENTS_PER_USER} custom subagents reached"
                    )
                row = (
                    await connection.execute(
                        text(
                            """
                            INSERT INTO user_subagents (
                              id, user_id, name, display_name, description,
                              system_prompt, allowed_tools, max_steps, enabled,
                              is_builtin_override, version, created_at, updated_at
                            )
                            VALUES (
                              :id, :user_id, :name, :display_name, :description,
                              :system_prompt, CAST(:allowed_tools AS JSONB), :max_steps, :enabled,
                              FALSE, 1, :now, :now
                            )
                            RETURNING *
                            """
                        ),
                        {
                            "id": candidate.id,
                            "user_id": user_id,
                            "name": candidate.name,
                            "display_name": candidate.display_name,
                            "description": candidate.description,
                            "system_prompt": candidate.system_prompt,
                            "allowed_tools": _json_dumps(candidate.allowed_tools),
                            "max_steps": candidate.max_steps,
                            "enabled": candidate.enabled,
                            "now": now,
                        },
                    )
                ).first()
                assert row is not None
                return _subagent_from_row(row)
        except IntegrityError as exc:
            raise ExtensionsConflictError(f"Subagent name '{name}' already exists") from exc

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
    ) -> UserSubagentConfig:
        from sqlalchemy import text

        cleaned_prompt = (
            validate_subagent_system_prompt(system_prompt)
            if system_prompt is not None
            else None
        )
        async with self.engine.begin() as connection:
            row = (
                await connection.execute(
                    text(
                        "SELECT * FROM user_subagents "
                        "WHERE user_id = :user_id AND name = :name AND deleted_at IS NULL "
                        "FOR UPDATE"
                    ),
                    {"user_id": user_id, "name": name},
                )
            ).first()
            if row is None:
                raise ExtensionsNotFoundError("Subagent not found")
            current = _subagent_from_row(row)
            if current.is_builtin_override:
                raise ExtensionsValidationError("Built-in subagent metadata cannot be modified")
            if current.version != expected_version:
                raise ExtensionsConflictError("Subagent version conflict")
            now = self._clock()
            updates: dict[str, Any] = {
                "version": current.version + 1,
                "updated_at": now,
            }
            if display_name is not None:
                updates["display_name"] = display_name
            if description is not None:
                updates["description"] = description
            if cleaned_prompt is not None:
                updates["system_prompt"] = cleaned_prompt
            if allowed_tools is not None:
                updates["allowed_tools"] = allowed_tools
            if max_steps is not None:
                updates["max_steps"] = max_steps
            if enabled is not None:
                updates["enabled"] = enabled
            validated = UserSubagentConfig.model_validate({**current.model_dump(), **updates})
            updated_row = (
                await connection.execute(
                    text(
                        """
                        UPDATE user_subagents
                        SET display_name = :display_name,
                            description = :description,
                            system_prompt = :system_prompt,
                            allowed_tools = CAST(:allowed_tools AS JSONB),
                            max_steps = :max_steps,
                            enabled = :enabled,
                            version = :version,
                            updated_at = :now
                        WHERE user_id = :user_id AND id = :id
                        RETURNING *
                        """
                    ),
                    {
                        "user_id": user_id,
                        "id": current.id,
                        "display_name": validated.display_name,
                        "description": validated.description,
                        "system_prompt": validated.system_prompt,
                        "allowed_tools": _json_dumps(validated.allowed_tools),
                        "max_steps": validated.max_steps,
                        "enabled": validated.enabled,
                        "version": validated.version,
                        "now": now,
                    },
                )
            ).first()
            assert updated_row is not None
            return _subagent_from_row(updated_row)

    async def set_subagent_enabled(
        self,
        user_id: int,
        name: str,
        *,
        enabled: bool,
        is_builtin_override: bool = False,
        display_name: str = "",
        description: str = "",
        system_prompt: str = "",
        allowed_tools: list[str] | None = None,
        max_steps: int = 4,
    ) -> UserSubagentConfig:
        from sqlalchemy import text

        async with self.engine.begin() as connection:
            row = (
                await connection.execute(
                    text(
                        "SELECT * FROM user_subagents "
                        "WHERE user_id = :user_id AND name = :name AND deleted_at IS NULL "
                        "FOR UPDATE"
                    ),
                    {"user_id": user_id, "name": name},
                )
            ).first()
            now = self._clock()
            if row is None:
                if not is_builtin_override:
                    raise ExtensionsNotFoundError("Subagent not found")
                candidate = UserSubagentConfig(
                    id=uuid4(),
                    user_id=user_id,
                    name=name,
                    display_name=display_name or name,
                    description=description or "Built-in subagent override",
                    system_prompt=system_prompt or "Built-in subagent prompt placeholder.",
                    allowed_tools=allowed_tools or [],
                    max_steps=max_steps,
                    enabled=enabled,
                    is_builtin_override=True,
                    version=1,
                    created_at=now,
                    updated_at=now,
                )
                inserted = (
                    await connection.execute(
                        text(
                            """
                            INSERT INTO user_subagents (
                              id, user_id, name, display_name, description,
                              system_prompt, allowed_tools, max_steps, enabled,
                              is_builtin_override, version, created_at, updated_at
                            )
                            VALUES (
                              :id, :user_id, :name, :display_name, :description,
                              :system_prompt, CAST(:allowed_tools AS JSONB), :max_steps, :enabled,
                              TRUE, 1, :now, :now
                            )
                            RETURNING *
                            """
                        ),
                        {
                            "id": candidate.id,
                            "user_id": user_id,
                            "name": candidate.name,
                            "display_name": candidate.display_name,
                            "description": candidate.description,
                            "system_prompt": candidate.system_prompt,
                            "allowed_tools": _json_dumps(candidate.allowed_tools),
                            "max_steps": candidate.max_steps,
                            "enabled": candidate.enabled,
                            "now": now,
                        },
                    )
                ).first()
                assert inserted is not None
                return _subagent_from_row(inserted)
            current = _subagent_from_row(row)
            updated_row = (
                await connection.execute(
                    text(
                        """
                        UPDATE user_subagents
                        SET enabled = :enabled,
                            version = version + 1,
                            updated_at = :now
                        WHERE user_id = :user_id AND id = :id
                        RETURNING *
                        """
                    ),
                    {"user_id": user_id, "id": current.id, "enabled": enabled, "now": now},
                )
            ).first()
            assert updated_row is not None
            return _subagent_from_row(updated_row)

    async def soft_delete_subagent(
        self, user_id: int, name: str, *, expected_version: int | None = None
    ) -> UserSubagentConfig:
        from sqlalchemy import text

        async with self.engine.begin() as connection:
            row = (
                await connection.execute(
                    text(
                        "SELECT * FROM user_subagents "
                        "WHERE user_id = :user_id AND name = :name FOR UPDATE"
                    ),
                    {"user_id": user_id, "name": name},
                )
            ).first()
            if row is None:
                raise ExtensionsNotFoundError("Subagent not found")
            current = _subagent_from_row(row)
            if current.is_builtin_override:
                raise ExtensionsValidationError("Built-in subagent cannot be deleted")
            if expected_version is not None and current.version != expected_version:
                raise ExtensionsConflictError("Subagent version conflict")
            if current.deleted_at is not None:
                return current
            now = self._clock()
            updated_row = (
                await connection.execute(
                    text(
                        """
                        UPDATE user_subagents
                        SET enabled = FALSE,
                            deleted_at = :now,
                            updated_at = :now,
                            version = version + 1
                        WHERE user_id = :user_id AND id = :id
                        RETURNING *
                        """
                    ),
                    {"user_id": user_id, "id": current.id, "now": now},
                )
            ).first()
            assert updated_row is not None
            return _subagent_from_row(updated_row)

    async def restore_subagent(self, user_id: int, name: str) -> UserSubagentConfig:
        from sqlalchemy import text
        from sqlalchemy.exc import IntegrityError

        try:
            async with self.engine.begin() as connection:
                row = (
                    await connection.execute(
                        text(
                            "SELECT * FROM user_subagents "
                            "WHERE user_id = :user_id AND name = :name "
                            "AND deleted_at IS NOT NULL FOR UPDATE"
                        ),
                        {"user_id": user_id, "name": name},
                    )
                ).first()
                if row is None:
                    raise ExtensionsNotFoundError("Deleted subagent not found")
                current = _subagent_from_row(row)
                now = self._clock()
                assert current.deleted_at is not None
                if current.deleted_at + timedelta(days=SOFT_DELETE_RETENTION_DAYS) < now:
                    raise ExtensionsValidationError("Subagent restore window expired")
                updated_row = (
                    await connection.execute(
                        text(
                            """
                            UPDATE user_subagents
                            SET enabled = TRUE,
                                deleted_at = NULL,
                                updated_at = :now,
                                version = version + 1
                            WHERE user_id = :user_id AND id = :id
                            RETURNING *
                            """
                        ),
                        {"user_id": user_id, "id": current.id, "now": now},
                    )
                ).first()
                assert updated_row is not None
                return _subagent_from_row(updated_row)
        except IntegrityError as exc:
            raise ExtensionsConflictError(f"Active subagent '{name}' already exists") from exc

    async def purge_subagents(self, user_id: int, subagent_ids: list[UUID]) -> list[UUID]:
        from sqlalchemy import text

        if not subagent_ids:
            return []
        async with self.engine.begin() as connection:
            rows = (
                await connection.execute(
                    text(
                        "DELETE FROM user_subagents "
                        "WHERE user_id = :user_id AND id = ANY(:ids) "
                        "AND is_builtin_override = FALSE RETURNING id"
                    ),
                    {"user_id": user_id, "ids": subagent_ids},
                )
            ).all()
            return [row[0] if isinstance(row[0], UUID) else UUID(str(row[0])) for row in rows]

    async def list_expired_deleted_subagents(
        self, user_id: int, now: datetime
    ) -> list[UserSubagentConfig]:
        from sqlalchemy import text

        cutoff = now - timedelta(days=SOFT_DELETE_RETENTION_DAYS)
        async with self.engine.connect() as connection:
            result = await connection.execute(
                text(
                    "SELECT * FROM user_subagents "
                    "WHERE user_id = :user_id AND is_builtin_override = FALSE "
                    "AND deleted_at IS NOT NULL AND deleted_at <= :cutoff"
                ),
                {"user_id": user_id, "cutoff": cutoff},
            )
            return [_subagent_from_row(row) for row in result]

    async def list_expired_deleted_users(self, now: datetime) -> list[int]:
        from sqlalchemy import text

        cutoff = now - timedelta(days=SOFT_DELETE_RETENTION_DAYS)
        async with self.engine.connect() as connection:
            rows = (
                await connection.execute(
                    text(
                        """
                        SELECT DISTINCT user_id FROM (
                            SELECT user_id FROM user_mcp_servers
                            WHERE deleted_at IS NOT NULL AND deleted_at <= :cutoff
                            UNION
                            SELECT user_id FROM user_subagents
                            WHERE is_builtin_override = FALSE
                              AND deleted_at IS NOT NULL AND deleted_at <= :cutoff
                        ) AS expired
                        ORDER BY user_id
                        """
                    ),
                    {"cutoff": cutoff},
                )
            ).scalars()
            return [int(uid) for uid in rows]
