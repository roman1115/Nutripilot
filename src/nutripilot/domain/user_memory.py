"""Controlled long-term user memory domain models and deterministic safety guards."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from nutripilot.safety.guards import RiskGuard, extract_declared_allergens
from nutripilot.tools.errors import ToolRuntimeError

MemoryCategory = Literal[
    "cooking_habit",
    "kitchen_equipment",
    "household",
    "routine",
    "taste_note",
]
MemoryStatus = Literal["active", "superseded", "deleted"]
MemorySourceKind = Literal["ui_manual", "chat_confirmed"]

MAX_ACTIVE_USER_MEMORIES = 50
MAX_INJECTED_USER_MEMORIES = 20
MAX_INJECTED_USER_MEMORY_CHARS = 2000

_MEDICAL_MEMORY_RE = re.compile(
    r"糖尿病|高血压|痛风|肾病|胃溃疡|甲状腺|医嘱|处方|服药|吃药|停药|换药|治疗"
)
_NUTRITION_TARGET_RE = re.compile(
    r"(?:每天|每日).{0,10}(?:千卡|大卡|kcal|克蛋白|g\s*蛋白)"
    r"|热量目标|蛋白目标|碳水目标|脂肪目标"
    r"|不超过\s*\d+(?:\.\d+)?\s*(?:千卡|大卡|kcal)",
    re.IGNORECASE,
)


def validate_user_memory_content(content: str, category: MemoryCategory) -> str:
    """Validate and normalize long-term memory text against injection and category rules."""

    cleaned = " ".join(content.split()).strip()
    if not 1 <= len(cleaned) <= 200:
        raise ToolRuntimeError(
            "MEMORY_INVALID_CONTENT",
            "长期记忆内容须为 1 至 200 个字符。",
            details={"category": category},
        )
    assessment = RiskGuard().assess(cleaned)
    if assessment.blocked:
        raise ToolRuntimeError(
            "MEMORY_POLICY_BLOCKED",
            assessment.safe_message or "该内容违反安全边界，不能保存为长期记忆。",
            details={"flags": assessment.flags},
        )
    allergens = extract_declared_allergens(cleaned)
    if allergens or "过敏" in cleaned:
        raise ToolRuntimeError(
            "MEMORY_CATEGORY_FORBIDDEN",
            "过敏原信息不能保存在长期记忆中，请使用「饮食偏好 - 过敏原」设置。",
            details={"reason": "allergen", "terms": allergens},
        )
    if _MEDICAL_MEMORY_RE.search(cleaned):
        raise ToolRuntimeError(
            "MEMORY_CATEGORY_FORBIDDEN",
            "疾病或医疗相关信息不能保存在长期记忆中。",
            details={"reason": "medical"},
        )
    if _NUTRITION_TARGET_RE.search(cleaned):
        raise ToolRuntimeError(
            "MEMORY_CATEGORY_FORBIDDEN",
            "精确热量或营养目标不能保存在长期记忆中，请使用「饮食记录 - 目标管理」设置。",
            details={"reason": "nutrition_target"},
        )
    return cleaned


class UserMemory(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    user_id: int = Field(gt=0)
    category: MemoryCategory
    content: str = Field(min_length=1, max_length=200)
    status: MemoryStatus = "active"
    supersedes_id: UUID | None = None
    source_kind: MemorySourceKind = "ui_manual"
    source_thread_id: str | None = Field(default=None, max_length=120)
    source_message_id: str | None = Field(default=None, max_length=160)
    version: int = Field(default=1, ge=1)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    deleted_at: datetime | None = None


class UserMemoryCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: MemoryCategory
    content: str = Field(min_length=1, max_length=200)
    supersedes_id: UUID | None = None

    @field_validator("content", mode="after")
    @classmethod
    def strip_content(cls, value: str) -> str:
        cleaned = " ".join(value.split()).strip()
        if not cleaned:
            raise ValueError("长期记忆内容不能为空。")
        return cleaned


class UserMemoryPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category: MemoryCategory | None = None
    content: str | None = Field(default=None, min_length=1, max_length=200)
    expected_version: int | None = Field(default=None, ge=1)

    @field_validator("content", mode="after")
    @classmethod
    def strip_optional_content(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = " ".join(value.split()).strip()
        if not cleaned:
            raise ValueError("长期记忆内容不能为空。")
        return cleaned

    @model_validator(mode="after")
    def ensure_non_empty(self) -> UserMemoryPatchRequest:
        if self.category is None and self.content is None:
            raise ValueError("至少提供 category 或 content 进行修改。")
        return self


class ManageUserMemoryArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["create", "update", "supersede", "delete"]
    memory_id: UUID | None = None
    category: MemoryCategory | None = None
    content: str | None = Field(default=None, min_length=1, max_length=200)
    expected_version: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def validate_action(self) -> ManageUserMemoryArgs:
        if self.action == "create":
            if self.category is None or not self.content or not self.content.strip():
                raise ValueError("新增长期记忆需要提供 category 和 content。")
            return self
        if self.memory_id is None:
            raise ValueError(f"{self.action} 操作需要提供 memory_id。")
        if self.action == "supersede" and (
            self.category is None or not self.content or not self.content.strip()
        ):
            raise ValueError("替代长期记忆需要提供新的 category 和 content。")
        if self.action == "update" and self.category is None and self.content is None:
            raise ValueError("更新长期记忆需要提供 category 或 content。")
        return self


def project_user_memories_for_context(
    memories: list[UserMemory],
    *,
    max_items: int = MAX_INJECTED_USER_MEMORIES,
    max_chars: int = MAX_INJECTED_USER_MEMORY_CHARS,
) -> list[dict[str, Any]]:
    """Return bounded active memory projections treated strictly as low-privilege background."""

    active = sorted(
        (item for item in memories if item.status == "active" and item.deleted_at is None),
        key=lambda item: item.updated_at,
        reverse=True,
    )
    projected: list[dict[str, Any]] = []
    used_chars = 0
    for item in active:
        if len(projected) >= max_items:
            break
        if used_chars + len(item.content) > max_chars:
            continue
        used_chars += len(item.content)
        projected.append(
            {
                "id": str(item.id),
                "category": item.category,
                "content": item.content,
                "updated_at": item.updated_at.isoformat(),
            }
        )
    return projected
