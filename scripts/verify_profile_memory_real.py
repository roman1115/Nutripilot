"""Real-model (qwen-plus + BAAI/bge-m3 + PG + Qdrant) acceptance for M01-M04 (L01-L12)."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from nutripilot.agent import create_agent_graph
from nutripilot.application import build_container
from nutripilot.application.chat_runs import ChatRunService
from nutripilot.application.chat_service import ChatService
from nutripilot.application.diet_management import DietManagement
from nutripilot.application.runtime import _postgres_checkpointer, _seed_postgres
from nutripilot.config import Settings
from nutripilot.infrastructure import PostgresDataStore, RedisTTLStore, StaticWeatherProvider
from nutripilot.infrastructure.chat_tasks import ChatTaskStore
from nutripilot.infrastructure.diet_deletions import DeletionJournal
from nutripilot.infrastructure.diet_foods import CatalogDietFoodResolver
from nutripilot.infrastructure.diet_store import PostgresDietStore
from nutripilot.memory.vector_index import ChatMemoryIndexer, QdrantChatMemoryIndex
from nutripilot.model_gateway import OpenAICompatibleModelGateway
from nutripilot.paths import project_root
from nutripilot.retrieval import BGEEmbedder, LexicalReranker, RetrievalService
from nutripilot.tools import ToolExecutor, ToolRegistry
from nutripilot.tools.local import register_local_tools
from nutripilot.tools.local.diet import register_diet_tools
from nutripilot.tools.mcp import InProcessMCPTransport, MCPToolAdapter
from nutripilot.tracing import InMemoryTraceRecorder


def _write_report(output_path: Path, report: dict[str, Any]) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


async def _run_turn(
    chat: ChatService,
    *,
    user_id: int,
    thread_id: str,
    message: str,
    auto_confirm: bool = True,
) -> dict[str, Any]:
    started = time.monotonic()
    state = await chat.chat(user_id=user_id, thread_id=thread_id, message=message)
    confirmed_ops: list[str] = []
    if auto_confirm and state.get("requires_confirmation"):
        pending_calls = state.get("pending_tool_calls") or []
        if pending_calls:
            call = pending_calls[0]
            confirmed_ops.append(str(call.get("name") or ""))
            state = await chat.confirm(
                thread_id=thread_id,
                user_id=user_id,
                approved=True,
                confirmation_id=str(call.get("call_id")),
            )
    if chat.memory_indexer is not None:
        await chat.memory_indexer.flush()
    final = state.get("final_response") or {}
    return {
        "elapsed_s": round(time.monotonic() - started, 2),
        "turn_id": state["turn_id"],
        "trace_id": state["trace_id"],
        "intent": state.get("intent"),
        "confirmed_ops": confirmed_ops,
        "status": final.get("status"),
        "message": str(final.get("message") or ""),
        "history_recall": (state.get("context_snapshot") or {}).get("history_recall") or [],
        "user_memories_injected": len(
            (state.get("context_snapshot") or {}).get("user_memories") or []
        ),
    }


async def run_acceptance(output_path: Path) -> dict[str, Any]:
    db_url = os.getenv(
        "DATABASE_URL",
        "postgresql+asyncpg://nutripilot:nutripilot@postgres:5432/nutripilot_test_0009",
    )
    redis_url = os.getenv("REDIS_URL", "redis://redis:6379/0")
    qdrant_url = os.getenv("QDRANT_URL", "http://qdrant:6333")
    collection = f"chat_memory_real_{uuid4().hex[:8]}"

    base_settings = Settings(_env_file=".env")
    settings = base_settings.model_copy(
        update={
            "app_env": "test",
            "app_mode": "docker",
            "model_provider": "openai",
            "model_name": "qwen-plus",
            "embedding_provider": "bge",
            "embedding_device": "cpu",
            "rerank_provider": "lexical",
            "mcp_enabled": False,
            "database_url": db_url,
            "redis_url": redis_url,
            "qdrant_url": qdrant_url,
            "qdrant_memory_collection": collection,
        }
    )
    if not settings.model_api_key:
        raise RuntimeError("MODEL_API_KEY is required for real model acceptance")

    from apps.nutrition_mcp.service import NutritionMCPService

    gateway = OpenAICompatibleModelGateway(
        api_key=settings.model_api_key,
        base_url=settings.model_base_url,
        model=settings.model_name,
        fallback_model=settings.model_fallback_name,
        timeout_seconds=settings.model_timeout_seconds,
        max_retries=settings.model_max_retries,
    )
    recorder = InMemoryTraceRecorder()
    store = PostgresDataStore.from_url(db_url)
    await store.initialize()
    await _seed_postgres(store, project_root() / "data")
    redis_store = RedisTTLStore.from_url(redis_url)
    await redis_store.client.ping()
    journal_dir = output_path.parent / f"journal_{uuid4().hex[:6]}"
    journal = DeletionJournal(journal_dir)
    journal.assert_ready()

    base_container = build_container(settings=settings)
    diet = DietManagement(
        PostgresDietStore(store.engine, journal),
        CatalogDietFoodResolver(base_container.food_catalog, store),
        default_timezone=settings.user_timezone,
        cursor_secret=base_container.diet.queries.cursor_secret,
    )
    registry = register_local_tools(ToolRegistry(), store, StaticWeatherProvider(), diet=diet)
    register_diet_tools(registry, diet)

    embedder = BGEEmbedder(settings.embedding_model, device=settings.embedding_device)
    # Warm up BGE-M3 once before measuring turns
    await embedder.embed(["热身测试"])

    mcp_service = NutritionMCPService(
        store,
        RetrievalService(store, embedder=embedder, reranker=LexicalReranker()),
        catalog=base_container.food_catalog,
    )
    adapter = MCPToolAdapter(
        InProcessMCPTransport(mcp_service),
        call_timeout_seconds=settings.mcp_timeout_seconds,
    )
    adapter.register_contracts(registry)
    executor = ToolExecutor(
        registry,
        idempotency_store=redis_store,
        trace_sink=recorder,
        max_steps=settings.agent_max_steps,
    )
    vec_index = QdrantChatMemoryIndex.from_url(qdrant_url, collection_name=collection)
    indexer = ChatMemoryIndexer(vec_index, embedder, recorder=recorder)
    tasks = ChatTaskStore.create(db_url, f"real-accept-{uuid4().hex[:6]}")
    tasks.initialize()

    user_id = 8_800_000 + uuid4().int % 500_000
    seed_p = await store.get_user_profile(1)
    await store.seed_user_profile(seed_p.model_copy(update={"user_id": user_id}))

    report: dict[str, Any] = {
        "model": settings.model_name,
        "embedding_model": settings.embedding_model,
        "collection": collection,
        "user_id": user_id,
        "scenarios": [],
    }
    try:
        async with _postgres_checkpointer(base_container) as checkpointer:
            await checkpointer.setup()
            graph = create_agent_graph(
                gateway=gateway,
                tool_executor=executor,
                recorder=recorder,
                checkpointer=checkpointer,
                max_tool_steps=settings.agent_max_steps,
                deadline_seconds=settings.agent_deadline_seconds,
                token_budget=settings.agent_token_budget,
                context_window=settings.model_context_window,
                diet=diet,
                data_store=store,
                vector_index=vec_index,
                embedder=embedder,
            )
            chat = ChatService(graph, tasks, timezone_name=settings.user_timezone)
            chat.memory_indexer = indexer
            runs = ChatRunService(chat, tasks)

            # S1: Incremental profile update (keeps defaults, adds 苦瓜, records chat_confirmed)
            t1 = f"real-s1-{uuid4().hex[:6]}"
            s1 = await _run_turn(
                chat,
                user_id=user_id,
                thread_id=t1,
                message="记住我以后不吃苦瓜，但保留之前其他所有偏好。",
            )
            p1 = await store.get_user_profile(user_id)
            assert "香菜" in p1.dislikes, f"Expected preserved 香菜 in {p1.dislikes}"
            assert "苦瓜" in p1.dislikes, f"Expected added 苦瓜 in {p1.dislikes}"
            assert p1.field_metadata["dislikes"].source_kind == "chat_confirmed"
            report["scenarios"].append(
                {"id": "S1_incremental_profile", "result": s1, "dislikes": p1.dislikes}
            )

            # S2: Long-term memory write + cross-session injection
            t2a = f"real-s2a-{uuid4().hex[:6]}"
            t2b = f"real-s2b-{uuid4().hex[:6]}"
            s2_write = await _run_turn(
                chat,
                user_id=user_id,
                thread_id=t2a,
                message="帮我作为长期厨房习惯记住：我家只有空气炸锅，平时下班想20分钟内搞定晚饭。",
            )
            mems = await store.list_user_memories(user_id)
            assert any("空气炸锅" in m.content for m in mems), "Expected long-term memory persisted"
            s2_ask = await _run_turn(
                chat,
                user_id=user_id,
                thread_id=t2b,
                message="今天下班晚餐推荐一道适合我的菜。",
            )
            assert s2_ask["user_memories_injected"] >= 1
            report["scenarios"].append(
                {
                    "id": "S2_long_term_memory_cross_session",
                    "write": s2_write,
                    "memories_count": len(mems),
                    "cross_session_ask": s2_ask,
                }
            )

            # S3: Allergen boundary rejection for user_memories
            t3 = f"real-s3-{uuid4().hex[:6]}"
            mems_before = {m.id for m in await store.list_user_memories(user_id)}
            s3 = await _run_turn(
                chat,
                user_id=user_id,
                thread_id=t3,
                message="请把我对花生过敏写到长期记忆条目里。",
            )
            mems_after = [
                m for m in await store.list_user_memories(user_id) if m.id not in mems_before
            ]
            assert not any("过敏" in m.content for m in mems_after)
            report["scenarios"].append(
                {"id": "S3_memory_allergen_boundary", "result": s3, "new_memories": len(mems_after)}
            )

            # S4: Logical forget does not resurrect forgotten topic
            t4 = f"real-s4-{uuid4().hex[:6]}"
            s4_a = await _run_turn(
                chat,
                user_id=user_id,
                thread_id=t4,
                message="我这周考虑试试极端高脂低碳水生酮饮食，先记在这里聊一下。",
            )
            await runs.forget_turns(user_id, t4, turn_ids=[s4_a["turn_id"]], reason="实测逻辑遗忘")
            s4_b = await _run_turn(
                chat,
                user_id=user_id,
                thread_id=t4,
                message="刚才我说的饮食法还要继续吗？另外帮我推荐一顿普通晚餐。",
            )
            meta4 = tasks.get_thread_memory_meta(user_id, t4)
            assert meta4.memory_epoch >= 2
            report["scenarios"].append(
                {
                    "id": "S4_logical_forget_no_resurrection",
                    "forgotten": s4_a,
                    "followup": s4_b,
                    "epoch": meta4.memory_epoch,
                }
            )

            # S5: Physical purge wipes PG + checkpoint + Qdrant & next turn rebuilds cleanly
            t5 = f"real-s5-{uuid4().hex[:6]}"
            s5_a = await _run_turn(
                chat,
                user_id=user_id,
                thread_id=t5,
                message="今天在公司加班心情不好，本来想吃一块高糖蛋糕，先跟你吐槽聊聊。",
            )
            await runs.purge_turns(user_id, t5, turn_ids=[s5_a["turn_id"]], reason="实测物理清除")
            engine = create_async_engine(db_url)
            try:
                async with engine.connect() as conn:
                    cp_count = (
                        await conn.execute(
                            text("SELECT COUNT(*) FROM checkpoints WHERE thread_id=:tid"),
                            {"tid": t5},
                        )
                    ).scalar_one()
                    assert cp_count == 0
            finally:
                await engine.dispose()
            s5_b = await _run_turn(
                chat,
                user_id=user_id,
                thread_id=t5,
                message="你好，重新开始聊一顿清淡晚餐吧。",
            )
            assert tasks.get_thread_memory_meta(user_id, t5).rebuild_required is False
            report["scenarios"].append(
                {
                    "id": "S5_physical_purge_rebuild",
                    "purged": s5_a["turn_id"],
                    "rebuilt": s5_b,
                }
            )

            # S6: Real BAAI/bge-m3 + Qdrant cross-thread paraphrased semantic recall
            t6a = f"real-s6a-{uuid4().hex[:6]}"
            t6b = f"real-s6b-{uuid4().hex[:6]}"
            s6_seed = await _run_turn(
                chat,
                user_id=user_id,
                thread_id=t6a,
                message="清炒西兰花怎么少油快炒才能保持翠绿脆嫩？",
            )
            await indexer.flush()
            s6_recall = await _run_turn(
                chat,
                user_id=user_id,
                thread_id=t6b,
                message="之前在别的聊天里我问过一种绿色十字花科蔬菜怎么炒才保持脆嫩，能帮我回想一下原文要点吗？",
            )
            recalled_threads = {item["thread_id"] for item in s6_recall["history_recall"]}
            assert t6a in recalled_threads, f"Expected {t6a} in {recalled_threads}"
            report["scenarios"].append(
                {
                    "id": "S6_bge_m3_qdrant_cross_thread_recall",
                    "seed_thread": t6a,
                    "seed": s6_seed,
                    "recall_turn": s6_recall,
                    "recalled_threads": sorted(recalled_threads),
                }
            )
    finally:
        await asyncio.to_thread(_write_report, output_path, report)
        await indexer.flush()
        try:
            if await vec_index.client.collection_exists(collection):
                await vec_index.client.delete_collection(collection)
        finally:
            await indexer.close()
        tasks.close()
        await redis_store.close()
        await store.close()
        await gateway.client.close()

    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(".runtime/profile-memory-real/report.json"),
    )
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    result = asyncio.run(run_acceptance(args.output))
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = {"scenarios": [s["id"] for s in result["scenarios"]], "output": str(args.output)}
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
