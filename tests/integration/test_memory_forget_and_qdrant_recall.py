"""Integration tests for M03 selective forget/purge APIs and M04 Qdrant hybrid recall."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from nutripilot.agent.graph import create_agent_graph
from nutripilot.agent.state import new_agent_state
from nutripilot.api.app import create_app
from nutripilot.application import build_container
from nutripilot.application.chat_runs import ChatRunService
from nutripilot.application.history import ConversationMessage
from nutripilot.application.runtime import _postgres_checkpointer
from nutripilot.config import Settings
from nutripilot.infrastructure.chat_tasks import ChatTaskStore
from nutripilot.infrastructure.diet_backup import reconcile_chat_memory_after_restore
from nutripilot.infrastructure.memory import InMemoryDataStore
from nutripilot.infrastructure.memory_schema import CHAT_MEMORY_PG_SCHEMA
from nutripilot.infrastructure.postgres import PostgresDataStore
from nutripilot.memory.vector_index import (
    ChatMemoryIndexer,
    ChatVectorRecord,
    QdrantChatMemoryIndex,
)
from nutripilot.model_gateway import FakeModelGateway
from nutripilot.retrieval import HashingEmbedder
from nutripilot.retrieval.models import Meal, NutritionFacts
from nutripilot.tools import ToolExecutor, ToolRegistry
from nutripilot.tracing import InMemoryTraceRecorder

TOKEN_1 = "test-memory-forget-token-user-0001"
TOKEN_2 = "test-memory-forget-token-user-0002"


def _headers(user_id: int) -> dict[str, str]:
    return {"Authorization": f"Bearer {TOKEN_1 if user_id == 1 else TOKEN_2}"}


def _seed_store() -> InMemoryDataStore:
    return InMemoryDataStore(
        meals=[
            Meal(
                id=5,
                name="清炒西兰花",
                aliases=["蒜蓉西兰花"],
                description="清爽高纤维绿叶菜。",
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
        ]
    )


def _settings(tokens: dict[str, int] | None = None) -> Settings:
    return Settings(
        _env_file=None,
        app_env="test",
        app_mode="demo",
        model_provider="fake",
        embedding_provider="hashing",
        rerank_provider="lexical",
        api_access_tokens=tokens or {},
    )


@pytest.mark.integration
def test_thread_memory_forget_purge_api_end_to_end() -> None:
    container = build_container(
        data_store=_seed_store(),
        settings=_settings({TOKEN_1: 1, TOKEN_2: 2}),
    )
    thread_id = f"mem-api-{uuid4().hex[:8]}"
    with TestClient(create_app(container)) as client:
        r1 = client.post(
            "/api/v1/chat",
            headers=_headers(1),
            json={"user_id": 1, "thread_id": thread_id, "message": "你好"},
        )
        assert r1.status_code == 200
        turn1 = r1.json()["turn_id"]

        r2 = client.post(
            "/api/v1/chat",
            headers=_headers(1),
            json={"user_id": 1, "thread_id": thread_id, "message": "谢谢"},
        )
        assert r2.status_code == 200
        turn2 = r2.json()["turn_id"]

        # Owner-scoped memory inspection
        mem = client.get(f"/api/v1/chat/threads/{thread_id}/memory", headers=_headers(1))
        assert mem.status_code == 200
        assert mem.headers["cache-control"] == "no-store"
        body = mem.json()
        assert body["memory_epoch"] == 1
        assert [t["turn_id"] for t in body["turns"]] == [turn1, turn2]

        # Cross-user blocked with 404
        assert (
            client.get(f"/api/v1/chat/threads/{thread_id}/memory", headers=_headers(2)).status_code
            == 404
        )

        # Logical forget turn 1: epoch increments, visible history remains, forgotten_turn_ids
        forgot = client.post(
            f"/api/v1/chat/threads/{thread_id}/memory/forget",
            headers=_headers(1),
            json={"turn_ids": [turn1], "reason": "不再保留这句"},
        )
        assert forgot.status_code == 200
        assert forgot.headers["cache-control"] == "no-store"
        forgot_body = forgot.json()
        assert forgot_body["memory_epoch"] == 2
        assert forgot_body["forgotten_turn_ids"] == [turn1]
        assert (
            len(
                client.get(
                    f"/api/v1/threads/{thread_id}/messages", headers=_headers(1)
                ).json()["items"]
            )
            == 4
        )

        # Simulate active run -> forget/purge blocked with 409
        assert container.chat_runs is not None
        busy_state = new_agent_state(
            message="并发中", user_id=1, thread_id=thread_id, turn_id="busy-t"
        )
        busy_state["run_id"] = f"run-{uuid4().hex}"
        container.chat_runs.store.submit(
            user_id=1,
            thread_id=thread_id,
            request_key=f"rk-{uuid4().hex}",
            request_hash=container.chat_runs.store.request_hash({"t": 1}),
            state=dict(busy_state),
            kind="chat",
            message=ConversationMessage(id="busy-t:user", role="user", content="并发中"),
            max_queued=20,
        )
        claimed = container.chat_runs.store.claim(4, 3, 30.0)
        assert claimed is not None
        assert (
            client.post(
                f"/api/v1/chat/threads/{thread_id}/memory/forget",
                headers=_headers(1),
                json={"turn_ids": [turn2]},
            ).status_code
            == 409
        )
        assert (
            client.post(
                f"/api/v1/chat/threads/{thread_id}/memory/purge-turns",
                headers=_headers(1),
                json={"turn_ids": [turn2]},
            ).status_code
            == 409
        )

        # Finish active run, then purge turn 1 physically
        container.chat_runs.store.finish(
            claimed["id"],
            claimed["version"],
            "completed",
            {"status": "completed"},
            ConversationMessage(id="busy-t:response", role="assistant", content="完成"),
            expected_memory_epoch=2,
        )

        purged = client.post(
            f"/api/v1/chat/threads/{thread_id}/memory/purge-turns",
            headers=_headers(1),
            json={"turn_ids": [turn1], "reason": "物理抹除"},
        )
        assert purged.status_code == 200
        purged_body = purged.json()
        assert purged_body["memory_epoch"] == 3
        assert purged_body["rebuild_required"] is True
        assert set(purged_body["purged_message_ids"]) == {f"{turn1}:user", f"{turn1}:response"}
        remaining_ids = {
            item["id"]
            for item in client.get(
                f"/api/v1/threads/{thread_id}/messages", headers=_headers(1)
            ).json()["items"]
        }
        assert f"{turn1}:user" not in remaining_ids

        # Subsequent turn rebuilds seamlessly and clears rebuild_required
        r3 = client.post(
            "/api/v1/chat",
            headers=_headers(1),
            json={"user_id": 1, "thread_id": thread_id, "message": "明白了"},
        )
        assert r3.status_code == 200
        assert (
            client.get(f"/api/v1/chat/threads/{thread_id}/memory", headers=_headers(1)).json()[
                "rebuild_required"
            ]
            is False
        )


@pytest.mark.integration
@pytest.mark.skipif(
    os.getenv("NUTRIPILOT_TEST_EXTERNAL") != "1",
    reason="External PostgreSQL and Qdrant required",
)
@pytest.mark.asyncio
async def test_postgres_and_qdrant_private_recall_forget_purge_and_reconcile() -> None:
    db_url = os.getenv(
        "DATABASE_URL",
        os.getenv(
            "NUTRIPILOT_TEST_DATABASE_URL",
            "postgresql+asyncpg://nutripilot:nutripilot@127.0.0.1:5432/nutripilot",
        ),
    )
    qdrant_url = os.getenv("QDRANT_URL", "http://127.0.0.1:6333")
    collection = f"chat_memory_test_{uuid4().hex[:10]}"

    settings = Settings(
        _env_file=None,
        app_env="test",
        app_mode="docker",
        model_provider="fake",
        embedding_provider="hashing",
        rerank_provider="lexical",
        database_url=db_url,
        qdrant_url=qdrant_url,
        qdrant_memory_collection=collection,
    )
    store = PostgresDataStore.from_url(db_url)
    await store.initialize()
    tasks = ChatTaskStore.create(db_url, f"qdrant-test-{uuid4().hex[:8]}")
    tasks.initialize()
    embedder = HashingEmbedder()
    vec_index = QdrantChatMemoryIndex.from_url(qdrant_url, collection_name=collection)
    indexer = ChatMemoryIndexer(vec_index, embedder)
    container = build_container(settings=settings)
    recorder = InMemoryTraceRecorder()

    user_1 = 9_100_000 + uuid4().int % 500_000
    user_2 = user_1 + 1
    th_1 = f"pgq-t1-{uuid4().hex[:8]}"
    th_2 = f"pgq-t2-{uuid4().hex[:8]}"
    th_u2 = f"pgq-u2-{uuid4().hex[:8]}"
    t_veg = f"turn-veg-{uuid4().hex[:6]}"
    t_part = f"turn-part-{uuid4().hex[:6]}"
    t_sec = f"turn-sec-{uuid4().hex[:6]}"

    try:
        # Ensure clean isolated PG schema assertions work
        async with store.engine.begin() as conn:
            for stmt in CHAT_MEMORY_PG_SCHEMA:
                await conn.execute(text(stmt))

        async with _postgres_checkpointer(container) as checkpointer:
            await checkpointer.setup()
            graph = create_agent_graph(
                gateway=FakeModelGateway(),
                tool_executor=ToolExecutor(ToolRegistry()),
                recorder=recorder,
                checkpointer=checkpointer,
                data_store=store,
                vector_index=vec_index,
                embedder=embedder,
            )

            # Persist turns for user_1 and user_2, plus non-indexable system & partial messages
            m_u1_a = ConversationMessage(
                id=f"{t_veg}:user",
                role="user",
                content="上次讨论清炒西兰花低脂做法",
                created_at=datetime(2026, 12, 3, 12, 0, tzinfo=UTC),
            )
            m_u1_b = ConversationMessage(
                id=f"{t_veg}:response",
                role="assistant",
                content="清炒西兰花少油少盐更适合减脂期晚餐。",
                created_at=datetime(2026, 12, 3, 12, 0, tzinfo=UTC),
                response={
                    "status": "completed",
                    "recommendations": [{"meal_id": 5, "name": "清炒西兰花"}],
                },
            )
            m_sys = ConversationMessage(
                id=f"{t_veg}:decision", role="system", content="已确认操作。"
            )
            m_partial = ConversationMessage(
                id=f"{t_part}:response",
                role="assistant",
                content="未核对的残段",
                response={"status": "failed", "unverified_partial": True},
            )
            m_u2 = ConversationMessage(
                id=f"{t_sec}:user",
                role="user",
                content="清炒西兰花属于用户2隐私",
                created_at=datetime(2026, 12, 3, 12, 5, tzinfo=UTC),
            )

            for mid_msg in (m_u1_a, m_u1_b, m_sys, m_partial):
                tasks.append(user_1, th_1, mid_msg)
            tasks.append(user_2, th_u2, m_u2)

            await indexer.index_messages(user_1, th_1, [m_u1_a, m_u1_b, m_sys, m_partial])
            await indexer.index_messages(user_2, th_u2, [m_u2])

            # Payload isolation check: no content field stored in Qdrant payload
            q_vec = (await embedder.embed(["清炒西兰花"]))[0]
            raw_pts = await vec_index.client.query_points(
                collection_name=collection, query=q_vec, limit=10, with_payload=True
            )
            for pt in getattr(raw_pts, "points", raw_pts):
                assert "content" not in (pt.payload or {})
                assert (pt.payload or {}).get("message_id") not in {
                    f"{t_veg}:decision",
                    f"{t_part}:response",
                }

            # Cross-thread recall for user_1 finds th_1 and excludes user_2
            graph.memory.history = tasks
            recall_state = new_agent_state(
                message="以前讨论过的清炒西兰花怎么吃",
                user_id=user_1,
                thread_id=th_2,
                turn_id="turn-ask",
            )
            recall_state["history_query"] = {
                "keywords": ["西兰花"],
                "scope": "all_threads",
                "semantic_query": "清炒西兰花减脂晚餐",
            }
            recalled = await graph.memory.recall(recall_state)
            snippets = recalled["context_snapshot"]["history_recall"]
            assert {s["thread_id"] for s in snippets} == {th_1}
            recalled_ids = {s["message_id"] for s in snippets}
            assert {f"{t_veg}:user", f"{t_veg}:response"} <= recalled_ids
            assert f"{t_part}:response" not in recalled_ids
            assert f"{t_sec}:user" not in recalled_ids

            # Write a checkpoint for th_1 then physically purge turn-veg
            await graph.compiled.aupdate_state(
                {"configurable": {"thread_id": th_1}},
                {
                    "user_id": user_1,
                    "thread_id": th_1,
                    "turn_id": t_veg,
                    "trace_id": "tr-pgq",
                    "memory_epoch": 1,
                    "messages": [],
                },
                as_node="memory_finalize",
            )
            # Check PG checkpoints table contains th_1 before purge
            engine = create_async_engine(db_url)
            try:
                async with engine.connect() as conn:
                    before_cp = (
                        await conn.execute(
                            text("SELECT COUNT(*) FROM checkpoints WHERE thread_id=:tid"),
                            {"tid": th_1},
                        )
                    ).scalar_one()
                    assert before_cp > 0

                chat_svc = container.chat_service
                chat_svc.graph = graph
                chat_svc.history = tasks
                chat_svc.memory_indexer = indexer
                run_svc = ChatRunService(chat_svc, tasks)

                purged = await run_svc.purge_turns(user_1, th_1, turn_ids=[t_veg])
                assert purged["memory_epoch"] == 2
                assert purged["rebuild_required"] is True

                async with engine.connect() as conn:
                    after_cp = (
                        await conn.execute(
                            text("SELECT COUNT(*) FROM checkpoints WHERE thread_id=:tid"),
                            {"tid": th_1},
                        )
                    ).scalar_one()
                    assert after_cp == 0
            finally:
                await engine.dispose()

            # Qdrant point removed
            after_hits = await vec_index.search(q_vec, user_id=user_1, limit=10)
            assert all(hit.message_id != f"{t_veg}:user" for hit in after_hits)

            # Inject stale phantom Qdrant point (simulating pre-purge backup restore) and reconcile
            await vec_index.upsert(
                [
                    ChatVectorRecord(
                        user_id=user_1,
                        thread_id=th_1,
                        turn_id="ghost-turn",
                        message_id="ghost-turn:user",
                        role="user",
                        created_at_ts=datetime.now(UTC).timestamp(),
                        meal_ids=[],
                        vector=q_vec,
                    )
                ]
            )
            rebuilt_count = await reconcile_chat_memory_after_restore(
                tasks, vec_index, embedder, user_id=user_1
            )
            assert rebuilt_count == 0
            assert await vec_index.search(q_vec, user_id=user_1, limit=10) == []
    finally:
        await indexer.flush()
        try:
            if await vec_index.client.collection_exists(collection):
                await vec_index.client.delete_collection(collection)
        finally:
            await indexer.close()
        tasks.close()
        await store.close()
