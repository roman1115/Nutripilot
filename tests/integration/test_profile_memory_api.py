"""Integration tests for M01 profile governance and M02 controlled long-term memories."""

from __future__ import annotations

import io
import json
import os
import time
import zipfile
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from nutripilot.api.app import create_app
from nutripilot.application import build_container
from nutripilot.config import Settings
from nutripilot.domain.enums import Phase
from nutripilot.infrastructure.diet_backup import replay_deletions
from nutripilot.infrastructure.diet_deletions import DeletionJournal
from nutripilot.infrastructure.diet_media import PrivateFiles
from nutripilot.infrastructure.diet_schema import (
    DIET_SCHEMA_V1,
    DIET_SCHEMA_V2,
    DIET_SCHEMA_V3,
    DIET_SCHEMA_V4,
    DIET_SCHEMA_V5,
    DIET_SCHEMA_V6,
)
from nutripilot.infrastructure.diet_store import PostgresDietStore
from nutripilot.infrastructure.memory import InMemoryDataStore
from nutripilot.infrastructure.memory_schema import CHAT_MEMORY_PG_SCHEMA, PROFILE_MEMORY_PG_SCHEMA
from nutripilot.infrastructure.postgres import PostgresDataStore
from nutripilot.model_gateway import FakeModelGateway
from nutripilot.retrieval.models import Meal, NutritionFacts
from nutripilot.tools.local.models import (
    ProfileOperation,
    RecordFeedbackArgs,
    UpdateUserProfileArgs,
)

TOKEN_1 = "test-profile-memory-token-user-0001"
TOKEN_2 = "test-profile-memory-token-user-0002"


def _headers(user_id: int, extra: dict[str, str] | None = None) -> dict[str, str]:
    token = TOKEN_1 if user_id == 1 else TOKEN_2
    base = {"Authorization": f"Bearer {token}"}
    if extra:
        base.update(extra)
    return base


def _seed_store() -> InMemoryDataStore:
    meal = Meal(
        id=5,
        name="清炒西兰花",
        aliases=["蒜蓉西兰花"],
        description="清爽少油的蒜蓉清炒西兰花。",
        meal_types=["lunch", "dinner"],
        ingredients=["西兰花", "蒜"],
        allergens=[],
        nutrition=NutritionFacts(
            calories_kcal=140,
            protein_g=5.0,
            carbohydrates_g=12.0,
            fat_g=7.0,
            serving_size="1盘",
        ),
        source="seed-fixture",
    )
    return InMemoryDataStore(meals=[meal])


def _test_settings(tmp_path=None, *, tokens: dict[str, int] | None = None) -> Settings:
    return Settings(
        _env_file=None,
        app_env="test",
        app_mode="test",
        model_provider="fake",
        embedding_provider="hashing",
        rerank_provider="lexical",
        api_access_tokens=tokens or {},
        diet_media_root=str(tmp_path / "media") if tmp_path is not None else None,
        diet_export_root=str(tmp_path / "exports") if tmp_path is not None else None,
    )


@pytest.mark.integration
def test_profile_etag_optimistic_lock_and_feedback_revoke_api(tmp_path) -> None:
    container = build_container(
        data_store=_seed_store(),
        settings=_test_settings(tmp_path, tokens={TOKEN_1: 1, TOKEN_2: 2}),
    )
    with TestClient(create_app(container)) as client:
        res1 = client.get("/api/v1/profile", headers=_headers(1))
        assert res1.status_code == 200
        assert res1.headers["etag"] == '"1"'
        assert res1.headers["cache-control"] == "no-store"

        res2 = client.put(
            "/api/v1/profile",
            headers=_headers(1, {"If-Match": '"1"'}),
            json={"operations": [{"field": "dislikes", "op": "add", "values": ["香菜"]}]},
        )
        assert res2.status_code == 200
        assert res2.headers["etag"] == '"2"'
        body2 = res2.json()
        assert body2["profile_version"] == 2
        assert body2["safety_version"] == 2
        assert body2["field_metadata"]["dislikes"]["source_kind"] == "ui_manual"

        # Stale If-Match rejected with 409
        stale = client.put(
            "/api/v1/profile",
            headers=_headers(1, {"If-Match": '"1"'}),
            json={"operations": [{"field": "location", "op": "set", "values": "上海"}]},
        )
        assert stale.status_code == 409
        assert stale.json()["detail"]["code"] == "PROFILE_VERSION_CONFLICT"

        # Feedback creation, listing, cross-user isolation, and revocation
        fb_res = client.post(
            "/api/v1/feedback",
            headers=_headers(1, {"Idempotency-Key": "fb-key-1"}),
            json={"meal_id": 5, "feedback_type": "dislike", "reason": "不想吃"},
        )
        assert fb_res.status_code == 200
        fb_id = fb_res.json()["id"]

        listed = client.get("/api/v1/feedback", headers=_headers(1)).json()
        assert len(listed) == 1
        assert listed[0]["meal_name"] == "清炒西兰花"
        assert listed[0]["revoked_at"] is None

        # User 2 cannot see or revoke User 1's feedback
        assert client.get("/api/v1/feedback", headers=_headers(2)).json() == []
        revoke_other = client.post(
            f"/api/v1/feedback/{fb_id}/revoke", headers=_headers(2)
        )
        assert revoke_other.status_code == 404

        revoked = client.post(
            f"/api/v1/feedback/{fb_id}/revoke?reason=恢复推荐", headers=_headers(1)
        )
        assert revoked.status_code == 200
        assert revoked.json()["revoked_at"] is not None
        assert revoked.json()["revoked_reason"] == "恢复推荐"


@pytest.mark.integration
def test_user_memories_api_crud_guards_isolation_and_privacy_purge_export(tmp_path) -> None:
    container = build_container(
        data_store=_seed_store(),
        settings=_test_settings(tmp_path, tokens={TOKEN_1: 1, TOKEN_2: 2}),
    )
    with TestClient(create_app(container)) as client:
        # Forbidden categories blocked with 422
        for bad_text in ("我对花生过敏", "我有高血压", "每天不超过1600千卡"):
            bad = client.post(
                "/api/v1/memories",
                headers=_headers(1),
                json={"category": "cooking_habit", "content": bad_text},
            )
            assert bad.status_code == 422
            assert bad.json()["detail"]["code"] == "MEMORY_CATEGORY_FORBIDDEN"

        # Valid memory creation
        created = client.post(
            "/api/v1/memories",
            headers=_headers(1),
            json={"category": "kitchen_equipment", "content": "家里只有空气炸锅和电饭煲"},
        )
        assert created.status_code == 201
        mem = created.json()
        mem_id = mem["id"]
        assert created.headers["etag"] == '"1"'

        # User 2 isolation
        assert client.get("/api/v1/memories", headers=_headers(2)).json() == []
        assert (
            client.patch(
                f"/api/v1/memories/{mem_id}",
                headers=_headers(2),
                json={"content": "越权修改"},
            ).status_code
            == 404
        )

        # Patch with If-Match and stale conflict
        patched = client.patch(
            f"/api/v1/memories/{mem_id}",
            headers=_headers(1, {"If-Match": '"1"'}),
            json={"content": "家里有空气炸锅、电饭煲和蒸锅"},
        )
        assert patched.status_code == 200
        assert patched.json()["version"] == 2
        assert (
            client.patch(
                f"/api/v1/memories/{mem_id}",
                headers=_headers(1, {"If-Match": '"1"'}),
                json={"content": "旧版本并发"},
            ).status_code
            == 409
        )

        # Soft delete & restore
        deleted = client.delete(f"/api/v1/memories/{mem_id}", headers=_headers(1))
        assert deleted.status_code == 200
        assert deleted.json()["status"] == "deleted"
        assert client.get("/api/v1/memories", headers=_headers(1)).json() == []

        restored = client.post(f"/api/v1/memories/{mem_id}/restore", headers=_headers(1))
        assert restored.status_code == 200
        assert restored.json()["status"] == "active"

        # Export ZIP includes profile_metadata.json, user_memories.json, feedback.json
        export_job = client.post(
            "/api/v1/diet/exports",
            headers=_headers(1, {"Idempotency-Key": "exp-1"}),
            json={"start_date": "2026-12-01", "end_date": "2026-12-07", "include_media": False},
        )
        assert export_job.status_code == 202
        job_id = export_job.json()["id"]
        for _ in range(250):
            job_state = client.get(f"/api/v1/diet/jobs/{job_id}", headers=_headers(1)).json()
            if job_state["state"] in {"succeeded", "failed"}:
                break
            time.sleep(0.02)
        assert job_state["state"] == "succeeded"

        downloaded = client.get(
            f"/api/v1/diet/exports/{job_id}/content", headers=_headers(1)
        )
        assert downloaded.status_code == 200
        archive_bytes = downloaded.content
        with zipfile.ZipFile(io.BytesIO(archive_bytes)) as zf:
            names = set(zf.namelist())
            assert {"profile_metadata.json", "user_memories.json", "feedback.json"} <= names
            exported_mems = json.loads(zf.read("user_memories.json").decode("utf-8"))
            assert len(exported_mems) == 1
            assert exported_mems[0]["id"] == mem_id

        # Cannot purge active memory before deleting
        assert (
            client.post(
                "/api/v1/diet/purge/previews",
                headers=_headers(1, {"Idempotency-Key": "purge-fail"}),
                json={"memory_ids": [mem_id]},
            ).status_code
            == 422
        )

        # Delete then permanently purge
        del_again = client.delete(f"/api/v1/memories/{mem_id}", headers=_headers(1))
        assert del_again.status_code == 200
        purge_preview = client.post(
            "/api/v1/diet/purge/previews",
            headers=_headers(1, {"Idempotency-Key": "purge-ok"}),
            json={"memory_ids": [mem_id]},
        )
        assert purge_preview.status_code == 201
        preview_data = purge_preview.json()
        purge_confirm = client.post(
            f"/api/v1/diet/purge/previews/{preview_data['id']}/confirm",
            headers=_headers(
                1,
                {"Idempotency-Key": "purge-confirm", "If-Match": f'"{preview_data["version"]}"'},
            ),
            json={
                "approved": True,
                "preview_version": preview_data["version"],
                "content_hash": preview_data["content_hash"],
            },
        )
        assert purge_confirm.status_code == 202
        assert (
            client.get("/api/v1/memories?include_deleted=true", headers=_headers(1)).json() == []
        )


@pytest.mark.integration
@pytest.mark.asyncio
async def test_output_guard_blocks_stale_safety_profile_and_allows_non_safety_change() -> None:
    gateway = FakeModelGateway()
    store = _seed_store()
    # Add a second meal so recommendation works cleanly.
    store._meals[6] = Meal(
        id=6,
        name="番茄炒蛋",
        aliases=["西红柿炒蛋"],
        description="家常番茄炒蛋。",
        meal_types=["lunch", "dinner"],
        ingredients=["番茄", "鸡蛋"],
        allergens=["鸡蛋"],
        nutrition=NutritionFacts(
            calories_kcal=210,
            protein_g=12.0,
            carbohydrates_g=8.0,
            fat_g=14.0,
            serving_size="1盘",
        ),
        source="seed-fixture",
    )
    container = build_container(gateway=gateway, data_store=store, settings=_test_settings())

    await store.update_user_profile(
        1,
        UpdateUserProfileArgs(
            operations=[ProfileOperation(field="allergens", op="add", values=["花生"])]
        ),
    )
    result = await container.chat_service.chat(
        user_id=1, message="推荐一道午餐", thread_id="safe-run"
    )
    assert result["phase"] == Phase.COMPLETED.value
    assert result["final_response"]["status"] == "completed"

    # Mutate safety_version between context_prepare and OutputGuard via OutputGuardNode:
    from nutripilot.agent.nodes.output import OutputGuardNode
    from nutripilot.safety import OutputGuard

    guard_node = OutputGuardNode(OutputGuard(), container.recorder, data_store=store)
    stale_out = await guard_node.run(
        {
            "trace_id": "t1",
            "thread_id": "th1",
            "turn_id": "turn1",
            "user_id": 1,
            "intent": "MEAL_RECOMMENDATION",
            "frozen_safety_version": 1,  # DB is now at safety_version=2
            "final_response": result["final_response"],
            "tool_results": [],
            "slots": {},
            "dietary_constraints": {"allergens": [], "excluded_ingredients": []},
            "risk_flags": [],
        }
    )
    assert stale_out["final_response"]["status"] == "stale_profile_blocked"
    assert stale_out["final_response"]["recommendations"] == []
    assert "PROFILE_SAFETY_STALE" in stale_out["risk_flags"]

    # Non-safety field update keeps safety_version unchanged, so OutputGuard allows publishing.
    await store.update_user_profile(
        1,
        UpdateUserProfileArgs(
            operations=[ProfileOperation(field="location", op="set", values="上海")]
        ),
    )
    fresh_out = await guard_node.run(
        {
            "trace_id": "t2",
            "thread_id": "th1",
            "turn_id": "turn2",
            "user_id": 1,
            "intent": "MEAL_RECOMMENDATION",
            "frozen_safety_version": 2,
            "final_response": result["final_response"],
            "tool_results": result["tool_results"],
            "candidate_ids": result.get("candidate_ids", []),
            "slots": result.get("slots", {}),
            "dietary_constraints": result.get(
                "dietary_constraints", {"allergens": ["花生"], "excluded_ingredients": []}
            ),
            "risk_flags": [],
        }
    )
    assert fresh_out["final_response"]["status"] == "completed"


@pytest.mark.integration
@pytest.mark.asyncio
async def test_chat_confirmation_for_incremental_profile_and_user_memory() -> None:
    gateway = FakeModelGateway()
    container = build_container(
        gateway=gateway, data_store=_seed_store(), settings=_test_settings()
    )
    await container.data_store.update_user_profile(
        1, UpdateUserProfileArgs(dislikes=["苦瓜"])
    )

    # 1. Incremental profile update via chat confirmation keeps existing dislikes.
    waiting_prof = await container.chat_service.chat(
        user_id=1, message="记住我不吃香菜", thread_id="prof-inc"
    )
    assert waiting_prof["phase"] == Phase.AWAITING_CONFIRMATION.value
    assert (await container.data_store.get_user_profile(1)).dislikes == ["苦瓜"]

    done_prof = await container.chat_service.confirm(
        thread_id="prof-inc",
        user_id=1,
        approved=True,
        confirmation_id=waiting_prof["pending_tool_calls"][0]["call_id"],
    )
    assert done_prof["phase"] == Phase.COMPLETED.value
    updated_prof = await container.data_store.get_user_profile(1)
    assert updated_prof.dislikes == ["苦瓜", "香菜"]
    assert updated_prof.field_metadata["dislikes"].source_kind == "chat_confirmed"

    # 2. Chat memory confirmation flow (queued planner call) + invalid category pre-blocked.
    gateway.queue_response(
        "planner",
        {
            "complete": False,
            "tool_calls": [
                {
                    "call_id": "mem-bad",
                    "name": "manage_user_memory",
                    "arguments": {
                        "action": "create",
                        "category": "cooking_habit",
                        "content": "我对虾蟹过敏",
                    },
                }
            ],
            "plan_summary": "尝试记录违规记忆",
        },
    )
    bad_mem = await container.chat_service.chat(
        user_id=1, message="记住我的饮食习惯：对虾蟹过敏", thread_id="mem-bad"
    )
    assert bad_mem["phase"] != Phase.AWAITING_CONFIRMATION.value
    assert await container.data_store.list_user_memories(1) == []

    gateway.queue_response(
        "planner",
        {
            "complete": False,
            "tool_calls": [
                {
                    "call_id": "mem-ok",
                    "name": "manage_user_memory",
                    "arguments": {
                        "action": "create",
                        "category": "routine",
                        "content": "工作日午饭只有 20 分钟备餐时间",
                    },
                }
            ],
            "plan_summary": "记录工作日备餐习惯",
        },
    )
    waiting_mem = await container.chat_service.chat(
        user_id=1, message="记住我工作日午饭只有 20 分钟", thread_id="mem-ok"
    )
    assert waiting_mem["phase"] == Phase.AWAITING_CONFIRMATION.value
    assert await container.data_store.list_user_memories(1) == []

    done_mem = await container.chat_service.confirm(
        thread_id="mem-ok",
        user_id=1,
        approved=True,
        confirmation_id=waiting_mem["pending_tool_calls"][0]["call_id"],
    )
    assert done_mem["phase"] == Phase.COMPLETED.value
    mems = await container.data_store.list_user_memories(1)
    assert len(mems) == 1
    assert mems[0].source_kind == "chat_confirmed"
    assert mems[0].source_thread_id == "mem-ok"


@pytest.mark.integration
@pytest.mark.skipif(
    os.getenv("NUTRIPILOT_TEST_EXTERNAL") != "1",
    reason="Set NUTRIPILOT_TEST_EXTERNAL=1 for isolated PostgreSQL M01/M02 verification.",
)
@pytest.mark.asyncio
async def test_postgres_m01_m02_migration_persistence_and_deletion_replay(tmp_path) -> None:
    db_url = os.getenv(
        "NUTRIPILOT_TEST_DATABASE_URL",
        "postgresql+asyncpg://nutripilot:nutripilot@127.0.0.1:5432/nutripilot",
    )
    schema = f"test_m01_m02_{uuid4().hex}"
    admin = create_async_engine(db_url)
    scoped = create_async_engine(
        db_url,
        connect_args={"server_settings": {"search_path": schema}},
        pool_size=4,
    )
    async with admin.begin() as conn:
        await conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    try:
        async with scoped.begin() as conn:
            await conn.execute(
                text(
                    "CREATE TABLE meals (id BIGINT PRIMARY KEY, payload JSONB NOT NULL, "
                    "updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())"
                )
            )
            await conn.execute(
                text(
                    "CREATE TABLE dietary_guidelines (id TEXT PRIMARY KEY, payload JSONB NOT NULL, "
                    "updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())"
                )
            )
            await conn.execute(
                text(
                    "CREATE TABLE user_profiles (user_id BIGINT PRIMARY KEY, "
                    "payload JSONB NOT NULL, updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())"
                )
            )
            await conn.execute(
                text(
                    "CREATE TABLE meal_plans (id TEXT PRIMARY KEY, user_id BIGINT NOT NULL, "
                    "idempotency_key TEXT NOT NULL, payload JSONB NOT NULL, "
                    "created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), "
                    "UNIQUE(user_id, idempotency_key))"
                )
            )
            await conn.execute(
                text(
                    "CREATE TABLE user_feedback (id TEXT PRIMARY KEY, user_id BIGINT NOT NULL, "
                    "idempotency_key TEXT NOT NULL, payload JSONB NOT NULL, "
                    "created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), "
                    "UNIQUE(user_id, idempotency_key))"
                )
            )
            await conn.execute(
                text(
                    "CREATE TABLE chat_threads (thread_id TEXT PRIMARY KEY, "
                    "user_id BIGINT NOT NULL, title TEXT NOT NULL, "
                    "updated_at DOUBLE PRECISION NOT NULL, snapshot TEXT)"
                )
            )
            await conn.execute(
                text(
                    "CREATE TABLE chat_messages (id TEXT PRIMARY KEY, thread_id TEXT NOT NULL "
                    "REFERENCES chat_threads(thread_id), position BIGINT NOT NULL, "
                    "payload TEXT NOT NULL, content TEXT NOT NULL, UNIQUE(thread_id, position))"
                )
            )
            for stmt in (
                *DIET_SCHEMA_V1,
                *DIET_SCHEMA_V2,
                *DIET_SCHEMA_V3,
                *DIET_SCHEMA_V4,
                *DIET_SCHEMA_V5,
                *DIET_SCHEMA_V6,
                *PROFILE_MEMORY_PG_SCHEMA,
                *CHAT_MEMORY_PG_SCHEMA,
            ):
                await conn.execute(text(stmt))

        pg_store = PostgresDataStore(scoped)
        seed = _seed_store()
        await pg_store.seed(await seed.all_meals(), [])

        p1 = await pg_store.update_user_profile(
            1,
            UpdateUserProfileArgs(
                operations=[ProfileOperation(field="dislikes", op="add", values=["香菜"])]
            ),
            source_kind="chat_confirmed",
            source_thread_id="th-pg",
        )
        assert p1.profile_version == 2
        assert p1.safety_version == 2
        assert p1.field_metadata["dislikes"].source_kind == "chat_confirmed"

        fb = await pg_store.record_feedback(
            1, RecordFeedbackArgs(meal_id=5, feedback_type="dislike"), "pg-fb-1"
        )
        revoked = await pg_store.revoke_feedback(1, fb.id, reason="复测撤销")
        assert revoked.revoked_at is not None and revoked.meal_name == "清炒西兰花"

        mem = await pg_store.create_user_memory(
            1, category="kitchen_equipment", content="家里有破壁机和电压力锅"
        )
        deleted_mem = await pg_store.delete_user_memory(1, mem.id)
        assert deleted_mem.deleted_at is not None

        journal = DeletionJournal(tmp_path / "deletions")
        diet_store = PostgresDietStore(scoped, journal)
        async with diet_store.transaction(1, default_timezone="Asia/Shanghai") as tx:
            from nutripilot.domain.diet_records import ResourceRef

            await tx.purge_resource(
                ResourceRef(kind="user_memory", id=mem.id, version=deleted_mem.version),
                deleted_mem.deleted_at,
            )
        assert await pg_store.get_user_memory(1, mem.id) is None

        # Simulate backup restore reintroducing deleted row, then replay deletion journal.
        async with scoped.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO user_memories(id, user_id, category, content, status, "
                    "source_kind, version, created_at, updated_at, deleted_at) "
                    "VALUES (:id, 1, 'kitchen_equipment', '家里有破壁机和电压力锅', 'deleted', "
                    "'ui_manual', :ver, NOW(), NOW(), :del)"
                ),
                {"id": mem.id, "ver": deleted_mem.version, "del": deleted_mem.deleted_at},
            )
            await conn.execute(text("DELETE FROM diet_purge_tombstones"))
        replayed = await replay_deletions(diet_store, journal, PrivateFiles(tmp_path / "media"))
        assert replayed >= 1
        assert await pg_store.get_user_memory(1, mem.id) is None
    finally:
        await scoped.dispose()
        async with admin.begin() as conn:
            await conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        await admin.dispose()
