from __future__ import annotations

import asyncio
import json
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from nutripilot.domain.user_memory import (
    MAX_ACTIVE_USER_MEMORIES,
    MemoryCategory,
    MemorySourceKind,
    UserMemory,
    validate_user_memory_content,
)
from nutripilot.retrieval.catalog import FoodCatalog, load_food_catalog
from nutripilot.retrieval.models import DietaryGuideline, Meal
from nutripilot.tools.errors import ToolRuntimeError
from nutripilot.tools.local.models import (
    CreateMealPlanArgs,
    FeedbackRecord,
    MealPlan,
    ProfileSourceKind,
    RecordFeedbackArgs,
    UpdateUserProfileArgs,
    UserProfile,
    WeatherContext,
    apply_profile_update,
)


class InMemoryDataStore:
    """Authoritative offline fallback used by tests and credential-free demos."""

    def __init__(
        self,
        *,
        meals: list[Meal] | None = None,
        guidelines: list[DietaryGuideline] | None = None,
        profiles: list[UserProfile] | None = None,
        catalog: FoodCatalog | None = None,
    ) -> None:
        self.catalog = catalog or FoodCatalog(sources=[], ingredients=[], recipes=[])
        self._meals = {meal.id: meal for meal in meals or []}
        self._guidelines = {item.id: item for item in guidelines or []}
        self._profiles = {profile.user_id: profile for profile in profiles or []}
        self._plans: dict[str, MealPlan] = {}
        self._feedback: dict[str, FeedbackRecord] = {}
        self._memories: dict[UUID, UserMemory] = {}
        self._write_keys: dict[tuple[str, int, str], str] = {}
        self._lock = asyncio.Lock()

    async def list_meals(self) -> list[Meal]:
        return [meal for meal in await self.all_meals() if meal.is_active]

    async def all_meals(self) -> list[Meal]:
        """Include archived records for seeding and historical references."""
        return [self._meals[key] for key in sorted(self._meals)]

    async def get_meal(self, meal_id: int) -> Meal | None:
        return self._meals.get(meal_id)

    async def get_meals(self, meal_ids: list[int]) -> list[Meal]:
        return [self._meals[meal_id] for meal_id in meal_ids if meal_id in self._meals]

    async def list_guidelines(self) -> list[DietaryGuideline]:
        return [self._guidelines[key] for key in sorted(self._guidelines)]

    async def get_user_profile(self, user_id: int) -> UserProfile:
        async with self._lock:
            profile = self._profiles.get(user_id)
            if profile is None:
                profile = UserProfile(user_id=user_id)
                self._profiles[user_id] = profile
            return profile.model_copy(deep=True)

    async def update_user_profile(
        self,
        user_id: int,
        update: UpdateUserProfileArgs,
        *,
        source_kind: ProfileSourceKind = "ui_manual",
        source_thread_id: str | None = None,
        source_message_id: str | None = None,
    ) -> UserProfile:
        async with self._lock:
            current = self._profiles.get(user_id, UserProfile(user_id=user_id))
            updated, _ = apply_profile_update(
                current,
                update,
                source_kind=source_kind,
                source_thread_id=source_thread_id,
                source_message_id=source_message_id,
            )
            self._profiles[user_id] = updated
            return updated.model_copy(deep=True)

    async def create_meal_plan(
        self, user_id: int, request: CreateMealPlanArgs, idempotency_key: str
    ) -> MealPlan:
        async with self._lock:
            storage_key = ("meal_plan", user_id, idempotency_key)
            existing_id = self._write_keys.get(storage_key)
            if existing_id is not None:
                return self._plans[existing_id].model_copy(deep=True)
            unknown_ids = sorted(
                {item.meal_id for item in request.items if item.meal_id not in self._meals}
            )
            if unknown_ids:
                raise ToolRuntimeError(
                    "MEAL_NOT_FOUND",
                    "One or more selected meals no longer exist.",
                    details={"meal_ids": unknown_ids},
                )
            retired_ids = sorted(
                {item.meal_id for item in request.items if not self._meals[item.meal_id].is_active}
            )
            if retired_ids:
                raise ToolRuntimeError(
                    "MEAL_RETIRED",
                    "已退役的餐食只能查看历史，不能加入新餐单。",
                    details={"meal_ids": retired_ids},
                )
            plan_id = str(uuid.uuid4())
            plan = MealPlan(
                id=plan_id,
                user_id=user_id,
                title=request.title,
                start_date=request.start_date,
                items=request.items,
                created_at=datetime.now(UTC),
                quality=request.quality,
            )
            self._plans[plan_id] = plan
            self._write_keys[storage_key] = plan_id
            return plan.model_copy(deep=True)

    async def record_feedback(
        self, user_id: int, request: RecordFeedbackArgs, idempotency_key: str
    ) -> FeedbackRecord:
        async with self._lock:
            if request.meal_id not in self._meals:
                raise ToolRuntimeError("MEAL_NOT_FOUND", "The selected meal no longer exists.")
            storage_key = ("feedback", user_id, idempotency_key)
            existing_id = self._write_keys.get(storage_key)
            if existing_id is not None:
                return self._feedback[existing_id].model_copy(deep=True)
            feedback_id = str(uuid.uuid4())
            feedback = FeedbackRecord(
                id=feedback_id,
                user_id=user_id,
                meal_id=request.meal_id,
                feedback_type=request.feedback_type,
                rating=request.rating,
                reason=request.reason,
                created_at=datetime.now(UTC),
            )
            self._feedback[feedback_id] = feedback
            self._write_keys[storage_key] = feedback_id
            return feedback.model_copy(deep=True)

    async def list_plans(self, user_id: int) -> list[MealPlan]:
        return [
            plan.model_copy(deep=True) for plan in self._plans.values() if plan.user_id == user_id
        ]

    async def list_feedback(self, user_id: int) -> list[FeedbackRecord]:
        return [
            feedback.model_copy(
                update={
                    "meal_name": self._meals[feedback.meal_id].name
                    if feedback.meal_id in self._meals
                    else feedback.meal_name
                },
                deep=True,
            )
            for feedback in self._feedback.values()
            if feedback.user_id == user_id
        ]

    async def revoke_feedback(
        self, user_id: int, feedback_id: str, *, reason: str | None = None
    ) -> FeedbackRecord:
        async with self._lock:
            record = self._feedback.get(feedback_id)
            if record is None or record.user_id != user_id:
                raise ToolRuntimeError("FEEDBACK_NOT_FOUND", "未找到对应的菜品反馈记录。")
            if record.revoked_at is None:
                record = record.model_copy(
                    update={"revoked_at": datetime.now(UTC), "revoked_reason": reason}
                )
                self._feedback[feedback_id] = record
            return record.model_copy(
                update={
                    "meal_name": self._meals[record.meal_id].name
                    if record.meal_id in self._meals
                    else record.meal_name
                },
                deep=True,
            )

    async def list_user_memories(
        self,
        user_id: int,
        *,
        category: MemoryCategory | None = None,
        include_superseded: bool = False,
        include_deleted: bool = False,
        query: str | None = None,
    ) -> list[UserMemory]:
        needle = query.strip().casefold() if query else ""
        allowed_status = {"active"}
        if include_superseded:
            allowed_status.add("superseded")
        if include_deleted:
            allowed_status.add("deleted")
        items = [
            item.model_copy(deep=True)
            for item in self._memories.values()
            if item.user_id == user_id
            and item.status in allowed_status
            and (category is None or item.category == category)
            and (not needle or needle in item.content.casefold())
        ]
        items.sort(key=lambda item: item.updated_at, reverse=True)
        return items

    async def get_user_memory(self, user_id: int, memory_id: UUID) -> UserMemory | None:
        item = self._memories.get(memory_id)
        if item is None or item.user_id != user_id:
            return None
        return item.model_copy(deep=True)

    async def create_user_memory(
        self,
        user_id: int,
        *,
        category: MemoryCategory,
        content: str,
        source_kind: MemorySourceKind = "ui_manual",
        source_thread_id: str | None = None,
        source_message_id: str | None = None,
        supersedes_id: UUID | None = None,
    ) -> UserMemory:
        cleaned = validate_user_memory_content(content, category)
        async with self._lock:
            now = datetime.now(UTC)
            replacing_active = False
            if supersedes_id is not None:
                target = self._memories.get(supersedes_id)
                if target is None or target.user_id != user_id or target.status == "deleted":
                    raise ToolRuntimeError("MEMORY_NOT_FOUND", "未找到要替代的长期记忆。")
                replacing_active = target.status == "active"
                if target.status == "active":
                    self._memories[supersedes_id] = target.model_copy(
                        update={
                            "status": "superseded",
                            "version": target.version + 1,
                            "updated_at": now,
                        }
                    )
            active_count = sum(
                1
                for item in self._memories.values()
                if item.user_id == user_id and item.status == "active"
            )
            if not replacing_active and active_count >= MAX_ACTIVE_USER_MEMORIES:
                raise ToolRuntimeError(
                    "MEMORY_LIMIT_EXCEEDED",
                    f"长期记忆已达 {MAX_ACTIVE_USER_MEMORIES} 条上限，请先清理或替代已有条目。",
                )
            memory = UserMemory(
                id=uuid4(),
                user_id=user_id,
                category=category,
                content=cleaned,
                status="active",
                supersedes_id=supersedes_id,
                source_kind=source_kind,
                source_thread_id=source_thread_id,
                source_message_id=source_message_id,
                version=1,
                created_at=now,
                updated_at=now,
            )
            self._memories[memory.id] = memory
            return memory.model_copy(deep=True)

    async def update_user_memory(
        self,
        user_id: int,
        memory_id: UUID,
        *,
        category: MemoryCategory | None = None,
        content: str | None = None,
        expected_version: int | None = None,
    ) -> UserMemory:
        async with self._lock:
            current = self._memories.get(memory_id)
            if current is None or current.user_id != user_id or current.status == "deleted":
                raise ToolRuntimeError("MEMORY_NOT_FOUND", "未找到对应的长期记忆。")
            if expected_version is not None and current.version != expected_version:
                raise ToolRuntimeError(
                    "MEMORY_VERSION_CONFLICT",
                    "该长期记忆已被修改，请刷新后重试。",
                    details={
                        "expected_version": expected_version,
                        "current_version": current.version,
                    },
                )
            new_category = category or current.category
            new_content = validate_user_memory_content(
                content if content is not None else current.content, new_category
            )
            updated = current.model_copy(
                update={
                    "category": new_category,
                    "content": new_content,
                    "version": current.version + 1,
                    "updated_at": datetime.now(UTC),
                }
            )
            self._memories[memory_id] = updated
            return updated.model_copy(deep=True)

    async def delete_user_memory(
        self,
        user_id: int,
        memory_id: UUID,
        *,
        expected_version: int | None = None,
    ) -> UserMemory:
        async with self._lock:
            current = self._memories.get(memory_id)
            if current is None or current.user_id != user_id:
                raise ToolRuntimeError("MEMORY_NOT_FOUND", "未找到对应的长期记忆。")
            if expected_version is not None and current.version != expected_version:
                raise ToolRuntimeError(
                    "MEMORY_VERSION_CONFLICT",
                    "该长期记忆已被修改，请刷新后重试。",
                    details={
                        "expected_version": expected_version,
                        "current_version": current.version,
                    },
                )
            if current.status == "deleted":
                return current.model_copy(deep=True)
            now = datetime.now(UTC)
            deleted = current.model_copy(
                update={
                    "status": "deleted",
                    "deleted_at": now,
                    "version": current.version + 1,
                    "updated_at": now,
                }
            )
            self._memories[memory_id] = deleted
            return deleted.model_copy(deep=True)

    async def restore_user_memory(self, user_id: int, memory_id: UUID) -> UserMemory:
        async with self._lock:
            current = self._memories.get(memory_id)
            if current is None or current.user_id != user_id:
                raise ToolRuntimeError("MEMORY_NOT_FOUND", "未找到对应的长期记忆。")
            if current.status == "active":
                return current.model_copy(deep=True)
            if current.status != "deleted":
                raise ToolRuntimeError("MEMORY_NOT_FOUND", "仅支持恢复已删除的长期记忆。")
            active_count = sum(
                1
                for item in self._memories.values()
                if item.user_id == user_id and item.status == "active"
            )
            if active_count >= MAX_ACTIVE_USER_MEMORIES:
                raise ToolRuntimeError(
                    "MEMORY_LIMIT_EXCEEDED",
                    f"长期记忆已达 {MAX_ACTIVE_USER_MEMORIES} 条上限，请先清理后再恢复。",
                )
            restored = current.model_copy(
                update={
                    "status": "active",
                    "deleted_at": None,
                    "version": current.version + 1,
                    "updated_at": datetime.now(UTC),
                }
            )
            self._memories[memory_id] = restored
            return restored.model_copy(deep=True)

    async def purge_user_memories(self, user_id: int, memory_ids: list[UUID]) -> list[UUID]:
        async with self._lock:
            purged: list[UUID] = []
            for memory_id in memory_ids:
                item = self._memories.get(memory_id)
                if item is not None and item.user_id == user_id:
                    del self._memories[memory_id]
                    purged.append(memory_id)
            return purged


class InMemoryTTLStore:
    def __init__(self) -> None:
        self._items: dict[str, tuple[float, Any]] = {}
        self._lock = asyncio.Lock()

    async def get(self, key: str) -> Any | None:
        async with self._lock:
            item = self._items.get(key)
            if item is None:
                return None
            expires_at, value = item
            if expires_at <= time.monotonic():
                self._items.pop(key, None)
                return None
            return value

    async def set(self, key: str, value: Any, ttl_seconds: int) -> None:
        async with self._lock:
            self._items[key] = (time.monotonic() + ttl_seconds, value)

    async def add_if_absent(self, key: str, value: Any, ttl_seconds: int) -> bool:
        async with self._lock:
            now = time.monotonic()
            item = self._items.get(key)
            if item is not None and item[0] > now:
                return False
            self._items[key] = (now + ttl_seconds, value)
            return True

    async def delete(self, key: str) -> None:
        async with self._lock:
            self._items.pop(key, None)


class StaticWeatherProvider:
    """Stable fallback that keeps the recommendation flow usable offline."""

    def __init__(self, default_temperature_c: float = 22.0) -> None:
        self.default_temperature_c = default_temperature_c

    async def get_weather(self, location: str) -> WeatherContext:
        normalised = location.strip() or "上海"
        temperature = self.default_temperature_c
        condition = "舒适"
        contexts = ["适合均衡、清淡的日常餐食"]
        if temperature >= 30:
            condition = "炎热"
            contexts = ["优先清爽餐食", "注意补充水分"]
        elif temperature <= 8:
            condition = "寒冷"
            contexts = ["可考虑温热餐食", "兼顾蔬菜和蛋白质"]
        return WeatherContext(
            location=normalised,
            condition=condition,
            temperature_c=temperature,
            humidity_percent=55,
            recommendation_context=contexts,
            observed_at=datetime.now(UTC),
            provider="offline-static",
        )


def load_seed_store(data_directory: str | Path) -> InMemoryDataStore:
    data_path = Path(data_directory)
    raw_meals = _load_json_array(data_path / "meals.json")
    for item in raw_meals:
        if "allergens" not in item or "ingredients" not in item:
            raise ValueError("Seed meals must explicitly declare ingredients and allergens")
        if not isinstance(item.get("nutrition"), dict) or not item["nutrition"].get("serving_size"):
            raise ValueError("Seed nutrition must include a serving size")
    meals = [
        Meal.model_validate(item).model_copy(update={"is_active": False}) for item in raw_meals
    ]
    catalog_paths = [data_path / f"{name}.json" for name in ("sources", "ingredients", "recipes")]
    catalog = load_food_catalog(data_path) if any(path.exists() for path in catalog_paths) else None
    if catalog is not None:
        meals.extend(catalog.calculated_meals())
    if len({meal.id for meal in meals}) != len(meals):
        raise ValueError("Duplicate meal IDs in seed data")
    names: dict[str, int] = {}
    for meal in meals:
        if not meal.ingredients:
            raise ValueError(f"Meal {meal.id} has no ingredient metadata")
        for name in (meal.name, *meal.aliases):
            key = name.strip().casefold()
            if not key or (key in names and names[key] != meal.id):
                raise ValueError(f"Empty or ambiguous meal name/alias in seed data: {name}")
            names[key] = meal.id
    guidelines = [
        DietaryGuideline.model_validate(item)
        for item in _load_json_array(data_path / "dietary_guidelines.json")
    ]
    profile_file = data_path / "profiles.json"
    profiles = (
        [UserProfile.model_validate(item) for item in _load_json_array(profile_file)]
        if profile_file.exists()
        else []
    )
    return InMemoryDataStore(meals=meals, guidelines=guidelines, profiles=profiles, catalog=catalog)


def _load_json_array(path: Path) -> list[dict[str, Any]]:
    with path.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, list):
        raise ValueError(f"Expected a JSON array in {path}")
    return payload
