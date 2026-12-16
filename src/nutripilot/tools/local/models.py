from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from nutripilot.tools.errors import ToolRuntimeError

PROFILE_SAFETY_FIELDS = frozenset({"allergens", "dietary_tags", "dislikes"})
PROFILE_LIST_FIELDS = frozenset(
    {"preferences", "cuisines", "dislikes", "allergens", "health_goals", "dietary_tags"}
)
PROFILE_SCALAR_FIELDS = frozenset({"display_name", "location"})

ProfileField = Literal[
    "display_name",
    "preferences",
    "cuisines",
    "dislikes",
    "allergens",
    "health_goals",
    "dietary_tags",
    "location",
]
ProfileSourceKind = Literal["ui_manual", "chat_confirmed", "seed", "legacy"]


def _normalize_terms(values: list[str]) -> list[str]:
    return sorted({value.strip().casefold() for value in values if value.strip()})


class FieldProvenance(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_kind: ProfileSourceKind = "legacy"
    source_thread_id: str | None = Field(default=None, max_length=120)
    source_message_id: str | None = Field(default=None, max_length=160)
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    field_version: int = Field(default=1, ge=1)


class UserProfile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: int = Field(gt=0)
    display_name: str | None = Field(default=None, max_length=80)
    preferences: list[str] = Field(default_factory=list)
    cuisines: list[str] = Field(default_factory=list)
    dislikes: list[str] = Field(default_factory=list)
    allergens: list[str] = Field(default_factory=list)
    health_goals: list[str] = Field(default_factory=list)
    dietary_tags: list[str] = Field(default_factory=list)
    daily_calorie_target: float | None = Field(default=None, gt=0, le=10_000)
    daily_protein_target_g: float | None = Field(default=None, ge=0, le=1_000)
    location: str | None = Field(default=None, max_length=100)
    profile_version: int = Field(default=1, ge=1)
    safety_version: int = Field(default=1, ge=1)
    field_metadata: dict[str, FieldProvenance] = Field(default_factory=dict)
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @field_validator(
        "preferences",
        "cuisines",
        "dislikes",
        "allergens",
        "health_goals",
        "dietary_tags",
        mode="after",
    )
    @classmethod
    def normalise_terms(cls, values: list[str]) -> list[str]:
        return _normalize_terms(values)


class ProfileOperation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: ProfileField
    op: Literal["set", "add", "remove", "clear"]
    values: list[str] | str | None = None

    @model_validator(mode="after")
    def validate_operation(self) -> ProfileOperation:
        if self.field in PROFILE_SCALAR_FIELDS:
            if self.op not in {"set", "clear"}:
                raise ValueError(f"标量字段 {self.field} 仅支持 set 或 clear 操作。")
            if self.op == "clear":
                if self.values not in (None, ""):
                    raise ValueError(f"清空字段 {self.field} 时不能传入 values。")
                self.values = None
                return self
            if not isinstance(self.values, str) or not self.values.strip():
                raise ValueError(f"设置标量字段 {self.field} 时需要非空字符串。")
            cleaned = self.values.strip()
            limit = 80 if self.field == "display_name" else 100
            if len(cleaned) > limit:
                raise ValueError(f"字段 {self.field} 长度不能超过 {limit} 个字符。")
            self.values = cleaned
            return self

        if self.op == "clear":
            if self.values not in (None, []):
                raise ValueError(f"清空列表字段 {self.field} 时不能传入 values。")
            self.values = []
            return self

        if isinstance(self.values, str):
            raw_items = [self.values]
        elif isinstance(self.values, list):
            raw_items = self.values
        else:
            raise ValueError(f"列表字段 {self.field} 的 {self.op} 操作需要字符串列表。")

        normalized = _normalize_terms(raw_items)
        if self.op in {"add", "remove"} and not normalized:
            raise ValueError(f"列表字段 {self.field} 的 {self.op} 操作至少需要一项非空值。")
        self.values = normalized
        return self


class GetUserProfileArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class GetUserFeedbackArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WeatherContext(BaseModel):
    model_config = ConfigDict(extra="forbid")

    location: str
    condition: str
    temperature_c: float
    humidity_percent: int = Field(ge=0, le=100)
    recommendation_context: list[str] = Field(default_factory=list)
    observed_at: datetime
    provider: str


class GetWeatherContextArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    location: str = Field(default="上海", min_length=1, max_length=100)


class MealPlanItemInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    meal_date: date
    meal_type: Literal["breakfast", "lunch", "dinner", "snack"]
    meal_id: int = Field(gt=0)
    note: str | None = Field(default=None, max_length=300)


class CreateMealPlanArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=120)
    start_date: date
    items: list[MealPlanItemInput] = Field(min_length=1, max_length=28)
    quality: dict[str, Any] | None = None


class MealPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    user_id: int
    title: str
    start_date: date
    items: list[MealPlanItemInput]
    created_at: datetime
    quality: dict[str, Any] | None = None


class RecordFeedbackArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    meal_id: int = Field(gt=0)
    feedback_type: Literal["like", "dislike", "replace", "rating"]
    rating: int | None = Field(default=None, ge=1, le=5)
    reason: str | None = Field(default=None, max_length=500)


class FeedbackRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    user_id: int
    meal_id: int
    feedback_type: str
    rating: int | None = None
    reason: str | None = None
    meal_name: str | None = None
    created_at: datetime
    revoked_at: datetime | None = None
    revoked_reason: str | None = None


class FeedbackHistory(BaseModel):
    """Verified feedback used as an explicit recommendation constraint."""

    model_config = ConfigDict(extra="forbid")

    records: list[FeedbackRecord] = Field(default_factory=list)
    excluded_meal_ids: list[int] = Field(default_factory=list)


class UpdateUserProfileArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: str | None = Field(default=None, max_length=80)
    preferences: list[str] | None = None
    cuisines: list[str] | None = None
    dislikes: list[str] | None = None
    allergens: list[str] | None = None
    health_goals: list[str] | None = None
    dietary_tags: list[str] | None = None
    daily_calorie_target: float | None = Field(default=None, gt=0, le=10_000)
    daily_protein_target_g: float | None = Field(default=None, ge=0, le=1_000)
    location: str | None = Field(default=None, max_length=100)
    operations: list[ProfileOperation] | None = Field(default=None, min_length=1, max_length=20)
    expected_version: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def validate_exclusive_mode(self) -> UpdateUserProfileArgs:
        direct_fields = self.model_fields_set - {"operations", "expected_version"}
        if self.operations is not None and direct_fields:
            raise ValueError("不能同时混用 operations 增量操作和直接字段覆盖。")
        return self

    def to_patch(self) -> dict[str, Any]:
        patch = self.model_dump(exclude_none=True, exclude={"operations", "expected_version"})
        for field in ("daily_calorie_target", "daily_protein_target_g"):
            if field in self.model_fields_set and getattr(self, field) is None:
                patch[field] = None
        return patch

    @field_validator(
        "preferences",
        "cuisines",
        "dislikes",
        "allergens",
        "health_goals",
        "dietary_tags",
        mode="after",
    )
    @classmethod
    def normalise_optional_terms(cls, values: list[str] | None) -> list[str] | None:
        if values is None:
            return None
        return _normalize_terms(values)


def apply_profile_update(
    current: UserProfile,
    update: UpdateUserProfileArgs,
    *,
    source_kind: ProfileSourceKind = "ui_manual",
    source_thread_id: str | None = None,
    source_message_id: str | None = None,
    now: datetime | None = None,
) -> tuple[UserProfile, list[dict[str, Any]]]:
    """Deterministically apply incremental or legacy updates with optimistic locking."""

    if update.expected_version is not None and update.expected_version != current.profile_version:
        raise ToolRuntimeError(
            "PROFILE_VERSION_CONFLICT",
            "饮食偏好已在其他位置更新，请刷新后重试。",
            details={
                "expected_version": update.expected_version,
                "current_version": current.profile_version,
            },
        )
    timestamp = now or datetime.now(UTC)
    candidate_data = current.model_dump()
    tracked_fields = PROFILE_SCALAR_FIELDS | PROFILE_LIST_FIELDS

    if update.operations is not None:
        for op in update.operations:
            if op.field in PROFILE_SCALAR_FIELDS:
                candidate_data[op.field] = op.values if op.op == "set" else None
            else:
                existing = list(candidate_data.get(op.field) or [])
                values = list(op.values or [])
                if op.op == "clear":
                    candidate_data[op.field] = []
                elif op.op == "set":
                    candidate_data[op.field] = values
                elif op.op == "add":
                    candidate_data[op.field] = _normalize_terms([*existing, *values])
                elif op.op == "remove":
                    removed = set(values)
                    candidate_data[op.field] = [item for item in existing if item not in removed]
    else:
        for field, value in update.to_patch().items():
            candidate_data[field] = value

    metadata = dict(current.field_metadata)
    diffs: list[dict[str, Any]] = []
    any_changed = False
    safety_changed = False
    for field in sorted(tracked_fields):
        before = getattr(current, field)
        after = candidate_data.get(field)
        if before == after:
            continue
        any_changed = True
        if field in PROFILE_SAFETY_FIELDS:
            safety_changed = True
        diffs.append({"field": field, "before": before, "after": after})
        prev = metadata.get(field)
        metadata[field] = FieldProvenance(
            source_kind=source_kind,
            source_thread_id=source_thread_id,
            source_message_id=source_message_id,
            updated_at=timestamp,
            field_version=(prev.field_version + 1) if prev else 1,
        )

    candidate_data["field_metadata"] = metadata
    if any_changed:
        candidate_data["profile_version"] = current.profile_version + 1
    if safety_changed:
        candidate_data["safety_version"] = current.safety_version + 1
    candidate_data["updated_at"] = timestamp
    return UserProfile.model_validate(candidate_data), diffs


class MutationReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resource_type: str
    resource_id: str
    action: str
