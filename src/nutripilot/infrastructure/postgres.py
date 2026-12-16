from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from nutripilot.domain.user_memory import (
    MAX_ACTIVE_USER_MEMORIES,
    MemoryCategory,
    MemorySourceKind,
    UserMemory,
    validate_user_memory_content,
)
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
    apply_profile_update,
)


class PostgresDataStore:
    """Optional PostgreSQL authority adapter using compact JSONB records.

    SQLAlchemy is imported lazily so the default in-memory demo has no database
    requirement. Alembic may own the same DDL in deployed environments.
    """

    def __init__(self, engine: Any) -> None:
        self.engine = engine

    @classmethod
    def from_url(cls, url: str, *, echo: bool = False) -> PostgresDataStore:
        try:
            from sqlalchemy.ext.asyncio import create_async_engine
        except ImportError as exc:
            raise RuntimeError("sqlalchemy is required to use PostgresDataStore") from exc
        return cls(create_async_engine(url, echo=echo, pool_pre_ping=True))

    async def initialize(self) -> None:
        from sqlalchemy import text

        statements = [
            """
            CREATE TABLE IF NOT EXISTS meals (
                id BIGINT PRIMARY KEY,
                payload JSONB NOT NULL,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS dietary_guidelines (
                id TEXT PRIMARY KEY,
                payload JSONB NOT NULL,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS user_profiles (
                user_id BIGINT PRIMARY KEY,
                payload JSONB NOT NULL,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS meal_plans (
                id TEXT PRIMARY KEY,
                user_id BIGINT NOT NULL,
                idempotency_key TEXT NOT NULL,
                payload JSONB NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE (user_id, idempotency_key)
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS user_feedback (
                id TEXT PRIMARY KEY,
                user_id BIGINT NOT NULL,
                idempotency_key TEXT NOT NULL,
                payload JSONB NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE (user_id, idempotency_key)
            )
            """,
        ]
        async with self.engine.begin() as connection:
            for statement in statements:
                await connection.execute(text(statement))
            from nutripilot.infrastructure.memory_schema import PROFILE_MEMORY_PG_SCHEMA

            for statement in PROFILE_MEMORY_PG_SCHEMA:
                await connection.execute(text(statement))

    async def seed(self, meals: list[Meal], guidelines: list[DietaryGuideline]) -> None:
        from sqlalchemy import text

        async with self.engine.begin() as connection:
            for meal in meals:
                await connection.execute(
                    text(
                        """
                        INSERT INTO meals (id, payload) VALUES (:id, CAST(:payload AS JSONB))
                        ON CONFLICT (id) DO UPDATE
                        SET payload = EXCLUDED.payload, updated_at = NOW()
                        """
                    ),
                    {"id": meal.id, "payload": _json(meal)},
                )
            for guideline in guidelines:
                await connection.execute(
                    text(
                        """
                        INSERT INTO dietary_guidelines (id, payload)
                        VALUES (:id, CAST(:payload AS JSONB))
                        ON CONFLICT (id) DO UPDATE
                        SET payload = EXCLUDED.payload, updated_at = NOW()
                        """
                    ),
                    {"id": guideline.id, "payload": _json(guideline)},
                )

    async def list_meals(self) -> list[Meal]:
        from sqlalchemy import text

        async with self.engine.connect() as connection:
            result = await connection.execute(
                text(
                    "SELECT payload FROM meals "
                    "WHERE COALESCE((payload->>'is_active')::boolean, true) ORDER BY id"
                )
            )
            return [Meal.model_validate(_payload(row[0])) for row in result]

    async def get_meal(self, meal_id: int) -> Meal | None:
        from sqlalchemy import text

        async with self.engine.connect() as connection:
            result = await connection.execute(
                text("SELECT payload FROM meals WHERE id = :id"), {"id": meal_id}
            )
            row = result.first()
            return Meal.model_validate(_payload(row[0])) if row else None

    async def get_meals(self, meal_ids: list[int]) -> list[Meal]:
        if not meal_ids:
            return []
        from sqlalchemy import bindparam, text

        async with self.engine.connect() as connection:
            result = await connection.execute(
                text("SELECT payload FROM meals WHERE id IN :ids").bindparams(
                    bindparam("ids", expanding=True)
                ),
                {"ids": list(set(meal_ids))},
            )
            meals = [Meal.model_validate(_payload(row[0])) for row in result]
            by_id = {meal.id: meal for meal in meals}
        return [by_id[meal_id] for meal_id in meal_ids if meal_id in by_id]

    async def list_guidelines(self) -> list[DietaryGuideline]:
        from sqlalchemy import text

        async with self.engine.connect() as connection:
            result = await connection.execute(
                text("SELECT payload FROM dietary_guidelines ORDER BY id")
            )
            return [DietaryGuideline.model_validate(_payload(row[0])) for row in result]

    async def get_user_profile(self, user_id: int) -> UserProfile:
        from sqlalchemy import text

        async with self.engine.connect() as connection:
            result = await connection.execute(
                text(
                    "SELECT payload, profile_version, safety_version "
                    "FROM user_profiles WHERE user_id = :user_id"
                ),
                {"user_id": user_id},
            )
            row = result.first()
        if not row:
            return UserProfile(user_id=user_id)
        profile = UserProfile.model_validate(_payload(row[0]))
        return profile.model_copy(
            update={
                "profile_version": max(profile.profile_version, int(row[1])),
                "safety_version": max(profile.safety_version, int(row[2])),
            }
        )

    async def update_user_profile(
        self,
        user_id: int,
        update: UpdateUserProfileArgs,
        *,
        source_kind: ProfileSourceKind = "ui_manual",
        source_thread_id: str | None = None,
        source_message_id: str | None = None,
    ) -> UserProfile:
        from sqlalchemy import text

        async with self.engine.begin() as connection:
            row = (
                await connection.execute(
                    text(
                        "SELECT payload, profile_version, safety_version "
                        "FROM user_profiles WHERE user_id = :user_id FOR UPDATE"
                    ),
                    {"user_id": user_id},
                )
            ).first()
            if row:
                raw = UserProfile.model_validate(_payload(row[0]))
                current = raw.model_copy(
                    update={
                        "profile_version": max(raw.profile_version, int(row[1])),
                        "safety_version": max(raw.safety_version, int(row[2])),
                    }
                )
            else:
                current = UserProfile(user_id=user_id)
            profile, _ = apply_profile_update(
                current,
                update,
                source_kind=source_kind,
                source_thread_id=source_thread_id,
                source_message_id=source_message_id,
            )
            await connection.execute(
                text(
                    """
                    INSERT INTO user_profiles (user_id, payload, profile_version, safety_version)
                    VALUES (:user_id, CAST(:payload AS JSONB), :pv, :sv)
                    ON CONFLICT (user_id) DO UPDATE
                    SET payload = EXCLUDED.payload,
                        profile_version = EXCLUDED.profile_version,
                        safety_version = EXCLUDED.safety_version,
                        updated_at = NOW()
                    """
                ),
                {
                    "user_id": user_id,
                    "payload": _json(profile),
                    "pv": profile.profile_version,
                    "sv": profile.safety_version,
                },
            )
        return profile

    async def seed_user_profile(self, profile: UserProfile) -> None:
        """Insert demo seed data once without overwriting persisted user changes."""

        from sqlalchemy import text

        async with self.engine.begin() as connection:
            await connection.execute(
                text(
                    """
                    INSERT INTO user_profiles (user_id, payload)
                    VALUES (:user_id, CAST(:payload AS JSONB))
                    ON CONFLICT (user_id) DO NOTHING
                    """
                ),
                {"user_id": profile.user_id, "payload": _json(profile)},
            )

    async def create_meal_plan(
        self, user_id: int, request: CreateMealPlanArgs, idempotency_key: str
    ) -> MealPlan:
        from sqlalchemy import text

        async with self.engine.connect() as connection:
            existing = await connection.execute(
                text(
                    "SELECT payload FROM meal_plans "
                    "WHERE user_id = :user_id AND idempotency_key = :key"
                ),
                {"user_id": user_id, "key": idempotency_key},
            )
            row = existing.first()
            if row:
                return MealPlan.model_validate(_payload(row[0]))
        meals = await self.get_meals([item.meal_id for item in request.items])
        by_id = {meal.id: meal for meal in meals}
        unknown_ids = [item.meal_id for item in request.items if item.meal_id not in by_id]
        if unknown_ids:
            raise ToolRuntimeError(
                "MEAL_NOT_FOUND",
                "One or more selected meals no longer exist.",
                details={"meal_ids": sorted(set(unknown_ids))},
            )
        retired_ids = sorted(meal.id for meal in meals if not meal.is_active)
        if retired_ids:
            raise ToolRuntimeError(
                "MEAL_RETIRED",
                "已退役的餐食只能查看历史，不能加入新餐单。",
                details={"meal_ids": retired_ids},
            )
        plan = MealPlan(
            id=str(uuid.uuid4()),
            user_id=user_id,
            title=request.title,
            start_date=request.start_date,
            items=request.items,
            created_at=datetime.now(UTC),
            quality=request.quality,
        )
        async with self.engine.begin() as connection:
            await connection.execute(
                text(
                    """
                    INSERT INTO meal_plans (id, user_id, idempotency_key, payload)
                    VALUES (:id, :user_id, :key, CAST(:payload AS JSONB))
                    ON CONFLICT (user_id, idempotency_key) DO NOTHING
                    """
                ),
                {
                    "id": plan.id,
                    "user_id": user_id,
                    "key": idempotency_key,
                    "payload": _json(plan),
                },
            )
            result = await connection.execute(
                text(
                    "SELECT payload FROM meal_plans "
                    "WHERE user_id = :user_id AND idempotency_key = :key"
                ),
                {"user_id": user_id, "key": idempotency_key},
            )
            row = result.first()
        return MealPlan.model_validate(_payload(row[0]))

    async def record_feedback(
        self, user_id: int, request: RecordFeedbackArgs, idempotency_key: str
    ) -> FeedbackRecord:
        from sqlalchemy import text

        if await self.get_meal(request.meal_id) is None:
            raise ToolRuntimeError("MEAL_NOT_FOUND", "The selected meal no longer exists.")
        feedback = FeedbackRecord(
            id=str(uuid.uuid4()),
            user_id=user_id,
            meal_id=request.meal_id,
            feedback_type=request.feedback_type,
            rating=request.rating,
            reason=request.reason,
            created_at=datetime.now(UTC),
        )
        async with self.engine.begin() as connection:
            await connection.execute(
                text(
                    """
                    INSERT INTO user_feedback (id, user_id, idempotency_key, payload)
                    VALUES (:id, :user_id, :key, CAST(:payload AS JSONB))
                    ON CONFLICT (user_id, idempotency_key) DO NOTHING
                    """
                ),
                {
                    "id": feedback.id,
                    "user_id": user_id,
                    "key": idempotency_key,
                    "payload": _json(feedback),
                },
            )
            result = await connection.execute(
                text(
                    "SELECT payload FROM user_feedback "
                    "WHERE user_id = :user_id AND idempotency_key = :key"
                ),
                {"user_id": user_id, "key": idempotency_key},
            )
            row = result.first()
        return FeedbackRecord.model_validate(_payload(row[0]))

    async def list_plans(self, user_id: int) -> list[MealPlan]:
        from sqlalchemy import text

        async with self.engine.connect() as connection:
            result = await connection.execute(
                text("SELECT payload FROM meal_plans WHERE user_id = :user_id ORDER BY created_at"),
                {"user_id": user_id},
            )
            return [MealPlan.model_validate(_payload(row[0])) for row in result]

    async def list_feedback(self, user_id: int) -> list[FeedbackRecord]:
        from sqlalchemy import text

        async with self.engine.connect() as connection:
            result = await connection.execute(
                text(
                    """
                    SELECT f.payload, f.revoked_at, f.revoked_reason,
                           m.payload->>'name' AS meal_name
                    FROM user_feedback f
                    LEFT JOIN meals m ON m.id = (f.payload->>'meal_id')::BIGINT
                    WHERE f.user_id = :user_id
                    ORDER BY f.created_at
                    """
                ),
                {"user_id": user_id},
            )
            records: list[FeedbackRecord] = []
            for row in result.mappings():
                record = FeedbackRecord.model_validate(_payload(row["payload"]))
                records.append(
                    record.model_copy(
                        update={
                            "revoked_at": row["revoked_at"] or record.revoked_at,
                            "revoked_reason": row["revoked_reason"]
                            if row["revoked_reason"] is not None
                            else record.revoked_reason,
                            "meal_name": row["meal_name"] or record.meal_name,
                        }
                    )
                )
            return records

    async def revoke_feedback(
        self, user_id: int, feedback_id: str, *, reason: str | None = None
    ) -> FeedbackRecord:
        from sqlalchemy import text

        async with self.engine.begin() as connection:
            row = (
                await connection.execute(
                    text(
                        """
                        SELECT f.payload, f.revoked_at, f.revoked_reason,
                               m.payload->>'name' AS meal_name
                        FROM user_feedback f
                        LEFT JOIN meals m ON m.id = (f.payload->>'meal_id')::BIGINT
                        WHERE f.id = :id AND f.user_id = :user_id
                        FOR UPDATE OF f
                        """
                    ),
                    {"id": feedback_id, "user_id": user_id},
                )
            ).mappings().first()
            if row is None:
                raise ToolRuntimeError("FEEDBACK_NOT_FOUND", "未找到对应的菜品反馈记录。")
            record = FeedbackRecord.model_validate(_payload(row["payload"]))
            revoked_at = row["revoked_at"] or record.revoked_at
            revoked_reason = (
                row["revoked_reason"]
                if row["revoked_reason"] is not None
                else record.revoked_reason
            )
            if revoked_at is None:
                revoked_at = datetime.now(UTC)
                revoked_reason = reason
                await connection.execute(
                    text(
                        """
                        UPDATE user_feedback
                        SET revoked_at = :revoked_at, revoked_reason = :revoked_reason
                        WHERE id = :id AND user_id = :user_id
                        """
                    ),
                    {
                        "id": feedback_id,
                        "user_id": user_id,
                        "revoked_at": revoked_at,
                        "revoked_reason": revoked_reason,
                    },
                )
            return record.model_copy(
                update={
                    "revoked_at": revoked_at,
                    "revoked_reason": revoked_reason,
                    "meal_name": row["meal_name"] or record.meal_name,
                }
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
        from sqlalchemy import text

        statuses = ["active"]
        if include_superseded:
            statuses.append("superseded")
        if include_deleted:
            statuses.append("deleted")
        clauses = ["user_id = :user_id", "status = ANY(:statuses)"]
        params: dict[str, Any] = {"user_id": user_id, "statuses": statuses}
        if category is not None:
            clauses.append("category = :category")
            params["category"] = category
        if query and query.strip():
            escaped = (
                query.strip()
                .replace("\\", "\\\\")
                .replace("%", "\\%")
                .replace("_", "\\_")
            )
            clauses.append("content ILIKE :query ESCAPE '\\'")
            params["query"] = f"%{escaped}%"
        sql = (
            "SELECT id, user_id, category, content, status, supersedes_id, source_kind, "
            "source_thread_id, source_message_id, version, created_at, updated_at, deleted_at "
            f"FROM user_memories WHERE {' AND '.join(clauses)} "
            "ORDER BY updated_at DESC, created_at DESC"
        )
        async with self.engine.connect() as connection:
            rows = (await connection.execute(text(sql), params)).mappings().all()
        return [_memory_from_row(row) for row in rows]

    async def get_user_memory(self, user_id: int, memory_id: UUID) -> UserMemory | None:
        from sqlalchemy import text

        async with self.engine.connect() as connection:
            row = (
                await connection.execute(
                    text(
                        "SELECT id, user_id, category, content, status, supersedes_id, "
                        "source_kind, source_thread_id, source_message_id, version, "
                        "created_at, updated_at, deleted_at "
                        "FROM user_memories WHERE user_id = :user_id AND id = :id"
                    ),
                    {"user_id": user_id, "id": memory_id},
                )
            ).mappings().first()
        return _memory_from_row(row) if row is not None else None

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
        from sqlalchemy import text

        cleaned = validate_user_memory_content(content, category)
        now = datetime.now(UTC)
        new_id = uuid4()
        async with self.engine.begin() as connection:
            replacing_active = False
            if supersedes_id is not None:
                target = (
                    await connection.execute(
                        text(
                            "SELECT status FROM user_memories "
                            "WHERE user_id = :user_id AND id = :sid FOR UPDATE"
                        ),
                        {"user_id": user_id, "sid": supersedes_id},
                    )
                ).mappings().first()
                if target is None or target["status"] == "deleted":
                    raise ToolRuntimeError("MEMORY_NOT_FOUND", "未找到要替代的长期记忆。")
                replacing_active = target["status"] == "active"
                if replacing_active:
                    await connection.execute(
                        text(
                            "UPDATE user_memories "
                            "SET status = 'superseded', version = version + 1, updated_at = :now "
                            "WHERE user_id = :user_id AND id = :sid"
                        ),
                        {"user_id": user_id, "sid": supersedes_id, "now": now},
                    )
            if not replacing_active:
                active_count = (
                    await connection.execute(
                        text(
                            "SELECT COUNT(*) FROM user_memories "
                            "WHERE user_id = :user_id AND status = 'active'"
                        ),
                        {"user_id": user_id},
                    )
                ).scalar_one()
                if int(active_count) >= MAX_ACTIVE_USER_MEMORIES:
                    raise ToolRuntimeError(
                        "MEMORY_LIMIT_EXCEEDED",
                        f"长期记忆已达 {MAX_ACTIVE_USER_MEMORIES} 条上限，请先清理或替代已有条目。",
                    )
            row = (
                await connection.execute(
                    text(
                        """
                        INSERT INTO user_memories (
                            id, user_id, category, content, status, supersedes_id,
                            source_kind, source_thread_id, source_message_id,
                            version, created_at, updated_at
                        )
                        VALUES (
                            :id, :user_id, :category, :content, 'active', :supersedes_id,
                            :source_kind, :source_thread_id, :source_message_id,
                            1, :now, :now
                        )
                        RETURNING id, user_id, category, content, status, supersedes_id,
                                  source_kind, source_thread_id, source_message_id,
                                  version, created_at, updated_at, deleted_at
                        """
                    ),
                    {
                        "id": new_id,
                        "user_id": user_id,
                        "category": category,
                        "content": cleaned,
                        "supersedes_id": supersedes_id,
                        "source_kind": source_kind,
                        "source_thread_id": source_thread_id,
                        "source_message_id": source_message_id,
                        "now": now,
                    },
                )
            ).mappings().one()
        return _memory_from_row(row)

    async def update_user_memory(
        self,
        user_id: int,
        memory_id: UUID,
        *,
        category: MemoryCategory | None = None,
        content: str | None = None,
        expected_version: int | None = None,
    ) -> UserMemory:
        from sqlalchemy import text

        async with self.engine.begin() as connection:
            existing = (
                await connection.execute(
                    text(
                        "SELECT id, user_id, category, content, status, supersedes_id, "
                        "source_kind, source_thread_id, source_message_id, version, "
                        "created_at, updated_at, deleted_at "
                        "FROM user_memories WHERE user_id = :user_id AND id = :id FOR UPDATE"
                    ),
                    {"user_id": user_id, "id": memory_id},
                )
            ).mappings().first()
            if existing is None or existing["status"] == "deleted":
                raise ToolRuntimeError("MEMORY_NOT_FOUND", "未找到对应的长期记忆。")
            current = _memory_from_row(existing)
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
            now = datetime.now(UTC)
            row = (
                await connection.execute(
                    text(
                        """
                        UPDATE user_memories
                        SET category = :category, content = :content,
                            version = version + 1, updated_at = :now
                        WHERE user_id = :user_id AND id = :id
                        RETURNING id, user_id, category, content, status, supersedes_id,
                                  source_kind, source_thread_id, source_message_id,
                                  version, created_at, updated_at, deleted_at
                        """
                    ),
                    {
                        "user_id": user_id,
                        "id": memory_id,
                        "category": new_category,
                        "content": new_content,
                        "now": now,
                    },
                )
            ).mappings().one()
        return _memory_from_row(row)

    async def delete_user_memory(
        self,
        user_id: int,
        memory_id: UUID,
        *,
        expected_version: int | None = None,
    ) -> UserMemory:
        from sqlalchemy import text

        async with self.engine.begin() as connection:
            existing = (
                await connection.execute(
                    text(
                        "SELECT id, user_id, category, content, status, supersedes_id, "
                        "source_kind, source_thread_id, source_message_id, version, "
                        "created_at, updated_at, deleted_at "
                        "FROM user_memories WHERE user_id = :user_id AND id = :id FOR UPDATE"
                    ),
                    {"user_id": user_id, "id": memory_id},
                )
            ).mappings().first()
            if existing is None:
                raise ToolRuntimeError("MEMORY_NOT_FOUND", "未找到对应的长期记忆。")
            current = _memory_from_row(existing)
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
                return current
            now = datetime.now(UTC)
            row = (
                await connection.execute(
                    text(
                        """
                        UPDATE user_memories
                        SET status = 'deleted', deleted_at = :now,
                            version = version + 1, updated_at = :now
                        WHERE user_id = :user_id AND id = :id
                        RETURNING id, user_id, category, content, status, supersedes_id,
                                  source_kind, source_thread_id, source_message_id,
                                  version, created_at, updated_at, deleted_at
                        """
                    ),
                    {"user_id": user_id, "id": memory_id, "now": now},
                )
            ).mappings().one()
        return _memory_from_row(row)

    async def restore_user_memory(self, user_id: int, memory_id: UUID) -> UserMemory:
        from sqlalchemy import text

        async with self.engine.begin() as connection:
            existing = (
                await connection.execute(
                    text(
                        "SELECT id, user_id, category, content, status, supersedes_id, "
                        "source_kind, source_thread_id, source_message_id, version, "
                        "created_at, updated_at, deleted_at "
                        "FROM user_memories WHERE user_id = :user_id AND id = :id FOR UPDATE"
                    ),
                    {"user_id": user_id, "id": memory_id},
                )
            ).mappings().first()
            if existing is None:
                raise ToolRuntimeError("MEMORY_NOT_FOUND", "未找到对应的长期记忆。")
            current = _memory_from_row(existing)
            if current.status == "active":
                return current
            if current.status != "deleted":
                raise ToolRuntimeError("MEMORY_NOT_FOUND", "仅支持恢复已删除的长期记忆。")
            active_count = (
                await connection.execute(
                    text(
                        "SELECT COUNT(*) FROM user_memories "
                        "WHERE user_id = :user_id AND status = 'active'"
                    ),
                    {"user_id": user_id},
                )
            ).scalar_one()
            if int(active_count) >= MAX_ACTIVE_USER_MEMORIES:
                raise ToolRuntimeError(
                    "MEMORY_LIMIT_EXCEEDED",
                    f"长期记忆已达 {MAX_ACTIVE_USER_MEMORIES} 条上限，请先清理后再恢复。",
                )
            now = datetime.now(UTC)
            row = (
                await connection.execute(
                    text(
                        """
                        UPDATE user_memories
                        SET status = 'active', deleted_at = NULL,
                            version = version + 1, updated_at = :now
                        WHERE user_id = :user_id AND id = :id
                        RETURNING id, user_id, category, content, status, supersedes_id,
                                  source_kind, source_thread_id, source_message_id,
                                  version, created_at, updated_at, deleted_at
                        """
                    ),
                    {"user_id": user_id, "id": memory_id, "now": now},
                )
            ).mappings().one()
        return _memory_from_row(row)

    async def purge_user_memories(self, user_id: int, memory_ids: list[UUID]) -> list[UUID]:
        from sqlalchemy import text

        if not memory_ids:
            return []
        async with self.engine.begin() as connection:
            rows = (
                await connection.execute(
                    text(
                        "DELETE FROM user_memories "
                        "WHERE user_id = :user_id AND id = ANY(:ids) RETURNING id"
                    ),
                    {"user_id": user_id, "ids": memory_ids},
                )
            ).scalars().all()
        return [UUID(str(value)) for value in rows]

    async def close(self) -> None:
        await self.engine.dispose()


def _memory_from_row(row: Any) -> UserMemory:
    return UserMemory.model_validate(
        {
            "id": row["id"],
            "user_id": row["user_id"],
            "category": row["category"],
            "content": row["content"],
            "status": row["status"],
            "supersedes_id": row["supersedes_id"],
            "source_kind": row["source_kind"],
            "source_thread_id": row["source_thread_id"],
            "source_message_id": row["source_message_id"],
            "version": row["version"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "deleted_at": row["deleted_at"],
        }
    )


def _json(model: Any) -> str:
    value = model.model_dump(mode="json") if hasattr(model, "model_dump") else model
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _payload(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value
