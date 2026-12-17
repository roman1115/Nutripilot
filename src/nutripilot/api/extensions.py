"""HTTP API router for web research capabilities, custom read-only MCPs, and subagents."""

from __future__ import annotations

from typing import Any, NoReturn, cast
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from nutripilot.application.container import ApplicationContainer
from nutripilot.application.extensions_service import ExtensionsService
from nutripilot.infrastructure.extensions_crypto import (
    ExtensionsSecretBox,
    ExtensionsSecretKeyMissingError,
)
from nutripilot.infrastructure.extensions_store import (
    ExtensionsConflictError,
    ExtensionsNotFoundError,
    ExtensionsValidationError,
)
from nutripilot.tools.external_mcp.ssrf import SSRFBlockedError

router = APIRouter(prefix="/api/v1/extensions", tags=["extensions"])


def _container(request: Request) -> ApplicationContainer:
    return cast("ApplicationContainer", request.app.state.container)


def _user_id(
    request: Request,
    x_user_id: int = Header(default=1, alias="X-User-ID", gt=0),
    container: ApplicationContainer = Depends(_container),
) -> int:
    owner = getattr(request.state, "user_id", None)
    if type(owner) is int and owner > 0:
        return owner
    if container.settings.app_mode in {"demo", "test"}:
        return x_user_id
    raise HTTPException(
        status_code=401,
        detail={"code": "IDENTITY_REQUIRED", "message": "需要认证身份。"},
    )


def _service(container: ApplicationContainer = Depends(_container)) -> ExtensionsService:
    if container.extensions_store is None:
        raise HTTPException(
            status_code=503,
            detail={"code": "EXTENSIONS_UNAVAILABLE", "message": "扩展配置存储尚未就绪。"},
        )
    secret_box = container.secret_box or ExtensionsSecretBox.from_settings(container.settings)
    client = (
        container.scoped_tool_resolver.external_mcp_client
        if container.scoped_tool_resolver is not None
        else None
    )
    return ExtensionsService(
        settings=container.settings,
        store=container.extensions_store,
        secret_box=secret_box,
        external_mcp_client=client,
        web_research_provider=container.web_research_provider,
    )


def _raise_http(exc: Exception) -> NoReturn:
    if isinstance(exc, ExtensionsNotFoundError):
        raise HTTPException(
            status_code=404, detail={"code": "NOT_FOUND", "message": str(exc)}
        ) from exc
    if isinstance(exc, ExtensionsConflictError):
        raise HTTPException(
            status_code=409, detail={"code": "CONFLICT", "message": str(exc)}
        ) from exc
    if isinstance(exc, ExtensionsSecretKeyMissingError):
        raise HTTPException(
            status_code=503,
            detail={"code": "EXTENSIONS_SECRET_KEY_MISSING", "message": str(exc)},
        ) from exc
    if isinstance(exc, SSRFBlockedError):
        raise HTTPException(
            status_code=400,
            detail={"code": "SSRF_BLOCKED", "message": str(exc)},
        ) from exc
    if isinstance(exc, (ExtensionsValidationError, ValueError)):
        raise HTTPException(
            status_code=400,
            detail={"code": "INVALID_EXTENSION_CONFIG", "message": str(exc)},
        ) from exc
    raise exc


class CreateMCPServerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=2, max_length=64)
    display_name: str = Field(min_length=1, max_length=80)
    endpoint: str = Field(min_length=1, max_length=512)
    auth_header_name: str | None = Field(default=None, max_length=128)
    auth_token: str | None = Field(default=None, max_length=4096)
    timeout_seconds: float = Field(default=8.0, ge=1.0, le=20.0)
    enabled: bool = True


class UpdateMCPServerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    display_name: str | None = Field(default=None, min_length=1, max_length=80)
    endpoint: str | None = Field(default=None, min_length=1, max_length=512)
    auth_header_name: str | None = Field(default=None, max_length=128)
    auth_token: str | None = Field(default=None, max_length=4096)
    clear_auth: bool = False
    timeout_seconds: float | None = Field(default=None, ge=1.0, le=20.0)
    enabled: bool | None = None
    enabled_tool_names: list[str] | None = Field(default=None, max_length=50)


class TestDraftMCPRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    endpoint: str = Field(min_length=1, max_length=512)
    auth_header_name: str | None = Field(default=None, max_length=128)
    auth_token: str | None = Field(default=None, max_length=4096)
    timeout_seconds: float = Field(default=8.0, ge=1.0, le=20.0)
    server_id: UUID | None = None


class CreateSubagentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=2, max_length=48)
    display_name: str = Field(min_length=1, max_length=64)
    description: str = Field(min_length=10, max_length=400)
    system_prompt: str = Field(min_length=20, max_length=4000)
    allowed_tools: list[str] = Field(default_factory=list, max_length=30)
    max_steps: int = Field(default=4, ge=1, le=6)
    enabled: bool = True


class UpdateSubagentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    display_name: str | None = Field(default=None, min_length=1, max_length=64)
    description: str | None = Field(default=None, min_length=10, max_length=400)
    system_prompt: str | None = Field(default=None, min_length=20, max_length=4000)
    allowed_tools: list[str] | None = Field(default=None, max_length=30)
    max_steps: int | None = Field(default=None, ge=1, le=6)
    enabled: bool | None = None


class ToggleSubagentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool


@router.get("/capabilities")
async def get_capabilities(
    user_id: int = Depends(_user_id),
    svc: ExtensionsService = Depends(_service),
) -> dict[str, Any]:
    return await svc.get_capabilities(user_id)


@router.get("/tools")
async def get_tools(
    user_id: int = Depends(_user_id),
    svc: ExtensionsService = Depends(_service),
) -> dict[str, Any]:
    return await svc.get_grouped_tools(user_id)


@router.get("/mcp-servers")
async def list_mcp_servers(
    include_deleted: bool = Query(default=False),
    user_id: int = Depends(_user_id),
    svc: ExtensionsService = Depends(_service),
) -> dict[str, Any]:
    items = await svc.list_mcp_servers(user_id, include_deleted=include_deleted)
    return {"items": [item.model_dump(mode="json") for item in items]}


@router.post("/mcp-servers", status_code=201)
async def create_mcp_server(
    payload: CreateMCPServerRequest,
    user_id: int = Depends(_user_id),
    svc: ExtensionsService = Depends(_service),
) -> dict[str, Any]:
    try:
        created = await svc.create_mcp_server(
            user_id,
            name=payload.name,
            display_name=payload.display_name,
            endpoint=payload.endpoint,
            auth_header_name=payload.auth_header_name,
            auth_token=payload.auth_token,
            timeout_seconds=payload.timeout_seconds,
            enabled=payload.enabled,
        )
        return created.model_dump(mode="json")
    except Exception as exc:
        _raise_http(exc)


@router.post("/mcp-servers/test-draft")
async def test_draft_mcp_server(
    payload: TestDraftMCPRequest,
    user_id: int = Depends(_user_id),
    svc: ExtensionsService = Depends(_service),
) -> dict[str, Any]:
    try:
        result = await svc.test_draft_mcp_server(
            user_id,
            endpoint=payload.endpoint,
            auth_header_name=payload.auth_header_name,
            auth_token=payload.auth_token,
            timeout_seconds=payload.timeout_seconds,
            server_id=payload.server_id,
        )
        return result.model_dump(mode="json")
    except Exception as exc:
        _raise_http(exc)


@router.patch("/mcp-servers/{server_id}")
async def update_mcp_server(
    server_id: UUID,
    payload: UpdateMCPServerRequest,
    user_id: int = Depends(_user_id),
    svc: ExtensionsService = Depends(_service),
) -> dict[str, Any]:
    try:
        updated = await svc.update_mcp_server(
            user_id,
            server_id,
            expected_version=payload.expected_version,
            display_name=payload.display_name,
            endpoint=payload.endpoint,
            timeout_seconds=payload.timeout_seconds,
            enabled=payload.enabled,
            enabled_tool_names=payload.enabled_tool_names,
            auth_header_name=payload.auth_header_name,
            auth_token=payload.auth_token,
            clear_auth=payload.clear_auth,
        )
        return updated.model_dump(mode="json")
    except Exception as exc:
        _raise_http(exc)


@router.delete("/mcp-servers/{server_id}")
async def delete_mcp_server(
    server_id: UUID,
    expected_version: int | None = Query(default=None, ge=1),
    user_id: int = Depends(_user_id),
    svc: ExtensionsService = Depends(_service),
) -> dict[str, Any]:
    try:
        deleted = await svc.soft_delete_mcp_server(
            user_id, server_id, expected_version=expected_version
        )
        return deleted.model_dump(mode="json")
    except Exception as exc:
        _raise_http(exc)


@router.post("/mcp-servers/{server_id}/restore")
async def restore_mcp_server(
    server_id: UUID,
    user_id: int = Depends(_user_id),
    svc: ExtensionsService = Depends(_service),
) -> dict[str, Any]:
    try:
        restored = await svc.restore_mcp_server(user_id, server_id)
        return restored.model_dump(mode="json")
    except Exception as exc:
        _raise_http(exc)


@router.post("/mcp-servers/{server_id}/test")
async def test_mcp_server(
    server_id: UUID,
    user_id: int = Depends(_user_id),
    svc: ExtensionsService = Depends(_service),
) -> dict[str, Any]:
    try:
        return await svc.test_mcp_server(user_id, server_id)
    except Exception as exc:
        _raise_http(exc)


@router.get("/subagents")
async def list_subagents(
    include_deleted: bool = Query(default=False),
    user_id: int = Depends(_user_id),
    svc: ExtensionsService = Depends(_service),
) -> dict[str, Any]:
    items = await svc.list_subagents(user_id, include_deleted=include_deleted)
    return {"items": items}


@router.post("/subagents", status_code=201)
async def create_subagent(
    payload: CreateSubagentRequest,
    user_id: int = Depends(_user_id),
    svc: ExtensionsService = Depends(_service),
) -> dict[str, Any]:
    try:
        return await svc.create_subagent(
            user_id,
            name=payload.name,
            display_name=payload.display_name,
            description=payload.description,
            system_prompt=payload.system_prompt,
            allowed_tools=payload.allowed_tools,
            max_steps=payload.max_steps,
            enabled=payload.enabled,
        )
    except Exception as exc:
        _raise_http(exc)


@router.put("/subagents/{name}")
async def update_subagent(
    name: str,
    payload: UpdateSubagentRequest,
    user_id: int = Depends(_user_id),
    svc: ExtensionsService = Depends(_service),
) -> dict[str, Any]:
    try:
        return await svc.update_subagent(
            user_id,
            name,
            expected_version=payload.expected_version,
            display_name=payload.display_name,
            description=payload.description,
            system_prompt=payload.system_prompt,
            allowed_tools=payload.allowed_tools,
            max_steps=payload.max_steps,
            enabled=payload.enabled,
        )
    except Exception as exc:
        _raise_http(exc)


@router.delete("/subagents/{name}")
async def delete_subagent(
    name: str,
    expected_version: int | None = Query(default=None, ge=1),
    user_id: int = Depends(_user_id),
    svc: ExtensionsService = Depends(_service),
) -> dict[str, Any]:
    try:
        return await svc.soft_delete_subagent(
            user_id, name, expected_version=expected_version
        )
    except Exception as exc:
        _raise_http(exc)


@router.patch("/subagents/{name}/toggle")
async def toggle_subagent(
    name: str,
    payload: ToggleSubagentRequest,
    user_id: int = Depends(_user_id),
    svc: ExtensionsService = Depends(_service),
) -> dict[str, Any]:
    try:
        return await svc.toggle_subagent(user_id, name, enabled=payload.enabled)
    except Exception as exc:
        _raise_http(exc)


@router.post("/subagents/{name}/restore")
async def restore_subagent(
    name: str,
    user_id: int = Depends(_user_id),
    svc: ExtensionsService = Depends(_service),
) -> dict[str, Any]:
    try:
        return await svc.restore_subagent(user_id, name)
    except Exception as exc:
        _raise_http(exc)
