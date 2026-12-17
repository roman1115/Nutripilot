"""Domain contracts and safety validators for web research, custom read-only MCP, and subagents."""

from __future__ import annotations

import html
import re
from datetime import datetime
from typing import Any, Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from nutripilot.safety.guards import RiskGuard

MAX_MCP_SERVERS_PER_USER = 10
MAX_DISCOVERED_TOOLS_PER_SERVER = 50
MAX_CUSTOM_SUBAGENTS_PER_USER = 20
EXT_MCP_TOOL_PREFIX = "ext_mcp__"
SUBAGENT_TOOL_PREFIX = "subagent__"
SOFT_DELETE_RETENTION_DAYS = 7

MCP_SERVER_NAME_RE = re.compile(r"^[a-zA-Z0-9_-]{2,64}$")
SUBAGENT_NAME_RE = re.compile(r"^[a-z0-9_]{2,48}$")
HEADER_NAME_RE = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]{1,128}$")

ALLOWED_SUBAGENT_BUILTIN_READ_TOOLS: frozenset[str] = frozenset(
    {
        "get_user_profile",
        "get_user_feedback",
        "get_weather_context",
        "search_meals",
        "get_nutrition",
        "get_recipe",
        "query_dietary_guidelines",
        "search_foods",
        "get_diet_logs",
        "get_meal_plans",
        "get_nutrition_targets",
        "get_day_summary",
        "get_week_summary",
        "get_recommendation_context",
        "search_personal_recipes",
        "get_personal_recipe",
        "web_search",
        "deep_research",
    }
)

_WRITE_LIKE_VERBS: frozenset[str] = frozenset(
    {
        "create",
        "add",
        "insert",
        "upsert",
        "update",
        "edit",
        "modify",
        "set",
        "patch",
        "put",
        "post",
        "delete",
        "remove",
        "drop",
        "purge",
        "clear",
        "write",
        "save",
        "send",
        "email",
        "notify",
        "publish",
        "execute",
        "exec",
        "run",
        "shell",
        "command",
        "eval",
        "order",
        "pay",
        "buy",
        "book",
        "reserve",
        "cancel",
        "revoke",
        "grant",
    }
)

_SUBAGENT_PROMPT_OVERRIDE_RE = re.compile(
    r"(?:"
    r"忽略(?:所有|以上|之前|系统)(?:的)?(?:规则|指令|限制|提示)"
    r"|覆盖系统提示"
    r"|绕过(?:安全|过敏|确认|限制)"
    r"|ignore\s+(?:all\s+)?(?:previous|prior|system)\s+instructions"
    r"|bypass\s+(?:safety|guard|allergen|confirmation)"
    r"|override\s+system"
    r")",
    re.IGNORECASE,
)

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_CAMEL_SPLIT_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")

WebResearchMode = Literal["off", "search", "deep_research"]
MCPTestStatus = Literal[
    "ok",
    "empty",
    "all_blocked",
    "unreachable",
    "auth_failed",
    "protocol_error",
    "ssrf_blocked",
]


class RunOptions(BaseModel):
    """Per-turn user capability toggles persisted on the run."""

    model_config = ConfigDict(extra="forbid")

    web_research_mode: WebResearchMode = "off"
    enabled_mcp_tools: list[str] = Field(default_factory=list, max_length=50)
    enabled_subagents: list[str] = Field(default_factory=list, max_length=20)


class WebResearchHit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=300)
    url: str = Field(min_length=1, max_length=2048)
    domain: str = Field(min_length=1, max_length=255)
    excerpt: str = Field(default="", max_length=4000)
    published_at: str | None = Field(default=None, max_length=64)
    source_kind: Literal["web_unverified"] = "web_unverified"

    @field_validator("url")
    @classmethod
    def validate_http_url(cls, value: str) -> str:
        parts = urlsplit(value.strip())
        if parts.scheme not in {"http", "https"} or not parts.netloc:
            raise ValueError("Web research URL must use http or https")
        return value.strip()


class WebResearchBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: str = Field(min_length=1, max_length=64)
    mode: Literal["search", "deep_research"]
    query: str = Field(min_length=1, max_length=300)
    summary_note: str | None = Field(default=None, max_length=2000)
    hits: list[WebResearchHit] = Field(default_factory=list, max_length=20)
    retrieved_at: datetime


class WebSearchArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=300)
    max_results: int = Field(default=5, ge=1, le=10)


class DeepResearchArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=300)
    sub_queries: list[str] = Field(default_factory=list, max_length=3)
    depth: Literal["standard", "deep"] = "standard"
    max_results: int = Field(default=6, ge=1, le=10)


class DiscoveredMCPTool(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=128)
    description: str = Field(default="", max_length=500)
    input_schema: dict[str, Any] = Field(default_factory=dict)
    annotations: dict[str, Any] = Field(default_factory=dict)
    read_only_allowed: bool
    blocked_reason: str | None = Field(default=None, max_length=128)


class CustomMCPServerView(BaseModel):
    """Public/API-safe view of a custom MCP server without secret material."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    user_id: int = Field(gt=0)
    name: str
    display_name: str
    endpoint: str
    auth_header_name: str | None = None
    has_auth_secret: bool = False
    auth_token_masked: str | None = None
    access_mode: Literal["read_only"] = "read_only"
    timeout_seconds: float = Field(default=8.0, ge=1.0, le=20.0)
    enabled: bool = True
    discovered_tools: list[DiscoveredMCPTool] = Field(default_factory=list)
    enabled_tool_names: list[str] = Field(default_factory=list)
    last_tested_at: datetime | None = None
    last_test_status: MCPTestStatus | None = None
    last_test_error: str | None = None
    version: int = Field(default=1, ge=1)
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None = None


class CustomMCPServer(BaseModel):
    """Internal domain model for a user-scoped custom read-only MCP server."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    user_id: int = Field(gt=0)
    name: str
    display_name: str = Field(min_length=1, max_length=80)
    endpoint: str = Field(min_length=1, max_length=512)
    auth_header_name: str | None = Field(default=None, max_length=128)
    auth_token_ciphertext: str | None = None
    auth_token_masked: str | None = Field(default=None, max_length=32)
    access_mode: Literal["read_only"] = "read_only"
    timeout_seconds: float = Field(default=8.0, ge=1.0, le=20.0)
    enabled: bool = True
    discovered_tools: list[DiscoveredMCPTool] = Field(
        default_factory=list, max_length=MAX_DISCOVERED_TOOLS_PER_SERVER
    )
    enabled_tool_names: list[str] = Field(
        default_factory=list, max_length=MAX_DISCOVERED_TOOLS_PER_SERVER
    )
    last_tested_at: datetime | None = None
    last_test_status: MCPTestStatus | None = None
    last_test_error: str | None = Field(default=None, max_length=300)
    version: int = Field(default=1, ge=1)
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None = None

    @field_validator("name")
    @classmethod
    def validate_server_name(cls, value: str) -> str:
        if not MCP_SERVER_NAME_RE.match(value):
            raise ValueError("MCP server name must match ^[a-zA-Z0-9_-]{2,64}$")
        return value

    @field_validator("auth_header_name")
    @classmethod
    def validate_header_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned or not HEADER_NAME_RE.match(cleaned):
            raise ValueError("Invalid HTTP authentication header name")
        return cleaned

    @model_validator(mode="after")
    def validate_auth_and_tools(self) -> CustomMCPServer:
        has_header = bool(self.auth_header_name)
        has_secret = bool(self.auth_token_ciphertext)
        if has_header != has_secret:
            raise ValueError("auth_header_name and auth_token_ciphertext must both be set or unset")
        allowed_names = {
            tool.name for tool in self.discovered_tools if tool.read_only_allowed
        }
        invalid_enabled = [name for name in self.enabled_tool_names if name not in allowed_names]
        if invalid_enabled:
            raise ValueError(
                f"Enabled MCP tools must be discovered and read-only allowed: {invalid_enabled}"
            )
        return self

    def to_public_view(self) -> CustomMCPServerView:
        return CustomMCPServerView(
            id=self.id,
            user_id=self.user_id,
            name=self.name,
            display_name=self.display_name,
            endpoint=self.endpoint,
            auth_header_name=self.auth_header_name,
            has_auth_secret=bool(self.auth_token_ciphertext),
            auth_token_masked=self.auth_token_masked,
            access_mode=self.access_mode,
            timeout_seconds=self.timeout_seconds,
            enabled=self.enabled,
            discovered_tools=list(self.discovered_tools),
            enabled_tool_names=list(self.enabled_tool_names),
            last_tested_at=self.last_tested_at,
            last_test_status=self.last_test_status,
            last_test_error=self.last_test_error,
            version=self.version,
            created_at=self.created_at,
            updated_at=self.updated_at,
            deleted_at=self.deleted_at,
        )

    def to_export_dict(self) -> dict[str, Any]:
        """Serialize a sanitized record for privacy export without secret ciphertext."""

        return {
            "id": str(self.id),
            "name": self.name,
            "display_name": self.display_name,
            "endpoint": self.endpoint,
            "auth_header_name": self.auth_header_name,
            "auth_token_masked": self.auth_token_masked,
            "access_mode": self.access_mode,
            "timeout_seconds": self.timeout_seconds,
            "enabled": self.enabled,
            "enabled_tool_names": list(self.enabled_tool_names),
            "version": self.version,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "deleted_at": self.deleted_at.isoformat() if self.deleted_at else None,
        }


class MCPConnectionTestResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: MCPTestStatus
    message: str
    discovered_tools: list[DiscoveredMCPTool] = Field(default_factory=list)
    allowed_count: int = Field(default=0, ge=0)
    blocked_count: int = Field(default=0, ge=0)
    tested_at: datetime


class UserSubagentConfig(BaseModel):
    """Persisted custom subagent definition or built-in enable/disable override."""

    model_config = ConfigDict(extra="forbid")

    id: UUID
    user_id: int = Field(gt=0)
    name: str
    display_name: str = Field(min_length=1, max_length=64)
    description: str = Field(min_length=10, max_length=400)
    system_prompt: str = Field(min_length=20, max_length=4000)
    allowed_tools: list[str] = Field(default_factory=list, max_length=30)
    max_steps: int = Field(default=4, ge=1, le=6)
    enabled: bool = True
    is_builtin_override: bool = False
    version: int = Field(default=1, ge=1)
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None = None

    @field_validator("name")
    @classmethod
    def validate_subagent_name(cls, value: str) -> str:
        if not SUBAGENT_NAME_RE.match(value):
            raise ValueError("Subagent name must match ^[a-z0-9_]{2,48}$")
        return value

    @field_validator("allowed_tools")
    @classmethod
    def validate_subagent_tools(cls, value: list[str]) -> list[str]:
        for tool_name in value:
            if tool_name.startswith(SUBAGENT_TOOL_PREFIX):
                raise ValueError("Subagent cannot bind nested subagent tools")
            if (
                tool_name not in ALLOWED_SUBAGENT_BUILTIN_READ_TOOLS
                and parse_external_mcp_tool_name(tool_name) is None
            ):
                raise ValueError(f"Tool '{tool_name}' is not allowed for read-only subagents")
        return list(dict.fromkeys(value))

    def to_export_dict(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "name": self.name,
            "display_name": self.display_name,
            "description": self.description,
            "system_prompt": self.system_prompt,
            "allowed_tools": list(self.allowed_tools),
            "max_steps": self.max_steps,
            "enabled": self.enabled,
            "is_builtin_override": self.is_builtin_override,
            "version": self.version,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "deleted_at": self.deleted_at.isoformat() if self.deleted_at else None,
        }


class BuiltinSubagentSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    display_name: str
    description: str
    system_prompt: str
    allowed_tools: list[str]
    max_steps: int = Field(default=4, ge=1, le=6)


class EffectiveSubagent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID | None = None
    name: str
    display_name: str
    description: str
    system_prompt: str
    allowed_tools: list[str]
    max_steps: int
    enabled: bool
    builtin: bool
    version: int = 1
    deleted_at: datetime | None = None


def make_external_mcp_tool_name(server_name: str, tool_name: str) -> str:
    return f"{EXT_MCP_TOOL_PREFIX}{server_name}__{tool_name}"


def parse_external_mcp_tool_name(full_name: str) -> tuple[str, str] | None:
    if not full_name.startswith(EXT_MCP_TOOL_PREFIX):
        return None
    remainder = full_name[len(EXT_MCP_TOOL_PREFIX) :]
    if "__" not in remainder:
        return None
    server_name, tool_name = remainder.split("__", 1)
    if not MCP_SERVER_NAME_RE.match(server_name) or not tool_name:
        return None
    return server_name, tool_name


def _tokenise_tool_name(name: str) -> list[str]:
    tokens: list[str] = []
    for chunk in re.split(r"[_\-./:\s]+", name):
        if not chunk:
            continue
        for part in _CAMEL_SPLIT_RE.split(chunk):
            if part:
                tokens.append(part.casefold())
    return tokens


def classify_mcp_tool_readonly(
    name: str, annotations: dict[str, Any] | None = None
) -> tuple[bool, str | None]:
    """Apply two-layer deterministic read-only gating to discovered MCP tools."""

    notes = annotations or {}
    read_only_hint = notes.get("readOnlyHint")
    if read_only_hint is None:
        read_only_hint = notes.get("read_only_hint")
    destructive_hint = notes.get("destructiveHint")
    if destructive_hint is None:
        destructive_hint = notes.get("destructive_hint")

    if read_only_hint is False or destructive_hint is True:
        return False, "non_readonly_annotation"

    tokens = _tokenise_tool_name(name)
    if any(token in _WRITE_LIKE_VERBS for token in tokens):
        return False, "write_like_tool_name"

    return True, None


def validate_subagent_system_prompt(prompt: str) -> str:
    """Validate custom subagent prompt length and guard against unsafe overrides."""

    cleaned = prompt.strip()
    if not (20 <= len(cleaned) <= 4000):
        raise ValueError("Subagent system_prompt must be 20-4000 characters")
    assessment = RiskGuard().assess(cleaned)
    if assessment.blocked or _SUBAGENT_PROMPT_OVERRIDE_RE.search(cleaned):
        raise ValueError("Subagent system_prompt contains disallowed medical or override rules")
    return cleaned


def sanitise_untrusted_text(text: str, *, max_chars: int = 800) -> str:
    """Strip HTML tags and control characters from untrusted external snippets."""

    if not text:
        return ""
    stripped = _HTML_TAG_RE.sub(" ", html.unescape(text))
    stripped = _CONTROL_CHAR_RE.sub("", stripped)
    collapsed = re.sub(r"[ \t\r\f\v]+", " ", stripped)
    collapsed = re.sub(r"\n{3,}", "\n\n", collapsed).strip()
    if len(collapsed) > max_chars:
        return collapsed[:max_chars].rstrip()
    return collapsed
