"""Unit tests for M03 memory epochs, selective forget/purge, and M04 hybrid recall."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import pytest
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import ValidationError

from nutripilot.agent.contracts import HistoryQuery, IntentOutput, normalize_history_query
from nutripilot.agent.state import new_agent_state
from nutripilot.application.chat_runs import ChatRunService
from nutripilot.application.chat_service import ChatService, ThreadBusyError
from nutripilot.application.history import (
    ConversationMessage,
    HistorySearchQuery,
)
from nutripilot.config import Settings
from nutripilot.domain.execution import ExecutionOwnershipLost
from nutripilot.infrastructure.chat_tasks import ChatTaskStore
from nutripilot.infrastructure.history import (
    InMemoryConversationStore,
    SQLiteConversationStore,
)
from nutripilot.infrastructure.run_store import SQLiteRunStore
from nutripilot.memory.nodes import MemoryNodes, archived_message
from nutripilot.memory.vector_index import (
    ChatMemoryIndexer,
    ChatVectorHit,
    InMemoryChatMemoryIndex,
    QdrantChatMemoryIndex,
)
from nutripilot.model_gateway import FakeModelGateway
from nutripilot.model_gateway.budget import BudgetedModelGateway, execution_budget
from nutripilot.retrieval import HashingEmbedder
from nutripilot.tracing import InMemoryTraceRecorder


def _seed_turn(
    store: Any,
    user_id: int,
    thread_id: str,
    turn_id: str,
    user_text: str,
    assistant_text: str,
    *,
    created_at: datetime | None = None,
    meals: list[dict[str, Any]] | None = None,
) -> None:
    ts = created_at or datetime.now(UTC)
    store.append(
        user_id,
        thread_id,
        ConversationMessage(
            id=f"{turn_id}:user",
            role="user",
            content=user_text,
            created_at=ts,
        ),
    )
    store.append(
        user_id,
        thread_id,
        ConversationMessage(
            id=f"{turn_id}:response",
            role="assistant",
            content=assistant_text,
            created_at=ts,
            response={"status": "completed", "recommendations": meals or []},
        ),
    )


@pytest.mark.parametrize("adapter", ["memory", "sqlite", "tasks"])
def test_logical_forget_increments_epoch_and_keeps_visible_history(tmp_path, adapter: str) -> None:
    if adapter == "memory":
        store: Any = InMemoryConversationStore()
    elif adapter == "sqlite":
        store = SQLiteConversationStore(SQLiteRunStore(tmp_path / "hist.sqlite"))
    else:
        store = ChatTaskStore.create()
        store.initialize()

    try:
        _seed_turn(store, 1, "t1", "turn-a", "我在尝试生酮饮食", "好的，先记录这个背景")
        _seed_turn(store, 1, "t1", "turn-b", "晚餐吃蒜蓉西兰花怎么样", "很清爽，适合晚餐")

        meta0 = store.get_thread_memory_meta(1, "t1")
        assert meta0.memory_epoch == 1

        meta1, affected = store.forget_turns(1, "t1", ["turn-a"], reason="不再需要生酮")
        assert meta1.memory_epoch == 2
        assert set(affected) == {"turn-a:user", "turn-a:response"}
        assert "turn-a" in meta1.forgotten_turn_ids

        # Visible chat log remains intact for UI inspection.
        visible = store.messages(1, "t1", 20, 0)
        assert [msg.id for msg in visible] == [
            "turn-a:user",
            "turn-a:response",
            "turn-b:user",
            "turn-b:response",
        ]

        # Context / search / turn hydration hide forgotten turn.
        assert [msg.id for msg in store.after_position(1, "t1", 0, 20)] == [
            "turn-b:user",
            "turn-b:response",
        ]
        assert store.turn_messages(1, "t1", "turn-a") == []
        assert store.search_messages(1, "t1", "生酮", 5) == []
        structured = store.search_structured(
            1, HistorySearchQuery(keywords=["生酮"]), current_thread_id="t1"
        )
        assert structured == []
    finally:
        if adapter == "tasks":
            store.close()


@pytest.mark.asyncio
async def test_load_drops_stale_summary_and_summarize_blocks_stale_epoch() -> None:
    store = ChatTaskStore.create()
    store.initialize()
    try:
        _seed_turn(store, 1, "th", "t1", "第一轮生酮", "第一轮助手生酮建议")
        _seed_turn(store, 1, "th", "t2", "第二轮清淡", "第二轮助手清淡建议")

        recorder = InMemoryTraceRecorder()
        gateway = BudgetedModelGateway(FakeModelGateway())
        memory = MemoryNodes(gateway, recorder)
        memory.history = store

        # Simulate state at epoch 1 containing forgotten summary & message.
        state = new_agent_state(message="继续", user_id=1, thread_id="th", turn_id="t3")
        state["memory_epoch"] = 1
        state["history_loaded_through"] = 4
        state["messages"] = [
            archived_message(
                ConversationMessage(id="t1:user", role="user", content="第一轮生酮", position=1)
            ),
            archived_message(
                ConversationMessage(
                    id="t1:response",
                    role="assistant",
                    content="第一轮助手生酮建议",
                    position=2,
                )
            ),
            archived_message(
                ConversationMessage(id="t2:user", role="user", content="第二轮清淡", position=3)
            ),
            archived_message(
                ConversationMessage(
                    id="t2:response",
                    role="assistant",
                    content="第二轮助手清淡建议",
                    position=4,
                )
            ),
            HumanMessage(id="t3:user", content="继续", additional_kwargs={"turn_id": "t3"}),
        ]
        state["memory_summary"] = {
            "version": 1,
            "covered_through_position": 2,
            "entries": [{"kind": "user", "text": "曾尝试生酮", "source_message_ids": ["t1:user"]}],
        }

        store.forget_turns(1, "th", ["t1"])

        # Anti-backfill check: stale epoch summarize refuses to overwrite.
        state["compression_candidate_ids"] = ["t2:user", "t2:response"]
        with execution_budget(seconds=5, tokens=24000):
            stale_sum = await memory.summarize(state)
        assert "memory_summary" not in stale_sum
        assert any(
            ev.event_type == "memory.summary_stale_epoch"
            for ev in recorder.get_trace(state["trace_id"])
        )

        # MemoryNodes.load detects epoch bump and rebuilds cleanly without forgotten t1.
        rebuilt = await memory.load(state)
        assert rebuilt["memory_epoch"] == 2
        assert rebuilt["memory_summary"] == {}
        added_ids = [str(msg.id) for msg in rebuilt["messages"] if msg.type != "remove"]
        assert "t1:user" not in added_ids
        assert "t1:response" not in added_ids
        assert set(added_ids) == {"t2:user", "t2:response", "t3:user"}
        assert any(
            ev.event_type == "memory.epoch_rebuilt"
            for ev in recorder.get_trace(state["trace_id"])
        )
    finally:
        store.close()


@pytest.mark.asyncio
async def test_physical_purge_idle_gate_checkpointer_clear_and_controlled_rebuild() -> None:
    store = ChatTaskStore.create()
    store.initialize()
    try:
        from nutripilot.agent.graph import create_agent_graph
        from nutripilot.infrastructure.memory import InMemoryDataStore
        from nutripilot.tools import ToolExecutor, ToolRegistry

        gateway = FakeModelGateway()
        recorder = InMemoryTraceRecorder()
        embedder = HashingEmbedder()
        vec_index = InMemoryChatMemoryIndex()
        indexer = ChatMemoryIndexer(vec_index, embedder, recorder=recorder)
        graph = create_agent_graph(
            gateway=gateway,
            tool_executor=ToolExecutor(ToolRegistry()),
            recorder=recorder,
            checkpointer=InMemorySaver(),
            data_store=InMemoryDataStore(),
            vector_index=vec_index,
            embedder=embedder,
        )
        chat = ChatService(graph, store)
        chat.memory_indexer = indexer
        runs = ChatRunService(chat, store)

        # Turn 1 and Turn 2 committed.
        _seed_turn(store, 1, "t-purge", "turn-1", "敏感隐私轮次", "隐私回复")
        _seed_turn(store, 1, "t-purge", "turn-2", "常规饮食讨论", "推荐清炒西兰花")
        await indexer.index_messages(1, "t-purge", store.messages(1, "t-purge", 10, 0))

        # Populate stale checkpoint with pending confirmation so we prove it gets wiped.
        await graph.compiled.aupdate_state(
            chat._config("t-purge"),
            {
                "user_id": 1,
                "thread_id": "t-purge",
                "turn_id": "turn-2",
                "trace_id": "tr-1",
                "memory_epoch": 1,
                "requires_confirmation": True,
                "pending_tool_calls": [{"call_id": "stale-call", "name": "update_user_profile"}],
                "messages": [
                    archived_message(
                        ConversationMessage(
                            id="turn-1:user",
                            role="user",
                            content="敏感隐私轮次",
                            position=1,
                        )
                    ),
                ],
            },
            as_node="memory_finalize",
        )

        # Busy thread gate blocks purge & forget while a run is queued.
        busy_state = new_agent_state(
            message="进行中", user_id=1, thread_id="t-purge", turn_id="turn-busy"
        )
        busy_state["run_id"] = "run-busy"
        store.submit(
            user_id=1,
            thread_id="t-purge",
            request_key="req-busy",
            request_hash=store.request_hash({"k": 1}),
            state=dict(busy_state),
            kind="chat",
            message=ConversationMessage(id="turn-busy:user", role="user", content="进行中"),
            max_queued=10,
        )
        with pytest.raises(ThreadBusyError):
            await runs.purge_turns(1, "t-purge", turn_ids=["turn-1"])
        with pytest.raises(ThreadBusyError):
            await runs.forget_turns(1, "t-purge", turn_ids=["turn-1"])

        # Complete the active run with epoch fence verification.
        claimed = store.claim(4, 3, 30.0)
        assert claimed is not None
        with pytest.raises(ExecutionOwnershipLost):
            store.finish(
                claimed["id"],
                claimed["version"],
                "completed",
                {"status": "completed"},
                ConversationMessage(id="turn-busy:response", role="assistant", content="完成"),
                expected_memory_epoch=999,
            )
        store.finish(
            claimed["id"],
            claimed["version"],
            "completed",
            {"status": "completed"},
            ConversationMessage(id="turn-busy:response", role="assistant", content="完成"),
            expected_memory_epoch=1,
        )

        # Idle physical purge clears PG rows, checkpointer, and vector index.
        result = await runs.purge_turns(1, "t-purge", turn_ids=["turn-1"])
        assert result["memory_epoch"] == 2
        assert result["rebuild_required"] is True
        assert set(result["purged_message_ids"]) == {"turn-1:user", "turn-1:response"}
        assert await graph.aget_state(chat._config("t-purge")) is None
        assert all(m.id.rsplit(":", 1)[0] != "turn-1" for m in store.messages(1, "t-purge", 50, 0))

        # Vector hits must not contain turn-1 anymore.
        vec = (await embedder.embed(["敏感隐私轮次"]))[0]
        hits = await vec_index.search(vec, user_id=1, limit=10)
        assert all(h.turn_id != "turn-1" for h in hits)

        # Next load rebuilds from surviving archive and clears rebuild_required.
        next_state = new_agent_state(
            message="继续吧", user_id=1, thread_id="t-purge", turn_id="turn-next"
        )
        rebuilt = await graph.memory.load(next_state)
        assert rebuilt["memory_epoch"] == 2
        assert rebuilt["pending_tool_calls"] == []
        assert rebuilt["requires_confirmation"] is False
        assert store.get_thread_memory_meta(1, "t-purge").rebuild_required is False
    finally:
        await indexer.close()
        store.close()


@pytest.mark.asyncio
async def test_trash_restore_marks_rebuild_required_and_prevents_resurrection() -> None:
    store = ChatTaskStore.create()
    store.initialize()
    try:
        _seed_turn(store, 1, "trash-th", "t1", "旧生酮", "旧回复")
        _seed_turn(store, 1, "trash-th", "t2", "清蒸鲈鱼", "高蛋白低脂")
        store.forget_turns(1, "trash-th", ["t1"])
        store.delete_thread(1, "trash-th")
        store.restore_thread(1, "trash-th")
        meta = store.get_thread_memory_meta(1, "trash-th")
        assert meta.rebuild_required is True
        assert meta.memory_epoch == 2

        memory = MemoryNodes(BudgetedModelGateway(FakeModelGateway()), InMemoryTraceRecorder())
        memory.history = store
        state = new_agent_state(message="你好", user_id=1, thread_id="trash-th", turn_id="t3")
        state["memory_epoch"] = 2  # Even if same epoch, rebuild_required forces rebuild
        state["memory_summary"] = {
            "version": 1,
            "entries": [{"kind": "user", "text": "旧生酮", "source_message_ids": ["t1:user"]}],
        }
        rebuilt = await memory.load(state)
        assert rebuilt["memory_summary"] == {}
        assert store.get_thread_memory_meta(1, "trash-th").rebuild_required is False
        msg_ids = {str(m.id) for m in rebuilt["messages"] if m.type != "remove"}
        assert msg_ids == {"t2:user", "t2:response", "t3:user"}
    finally:
        store.close()


def test_history_query_isolation_and_structured_contracts() -> None:
    # Settings blocks sharing private chat collection with meal_search
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            qdrant_collection="meal_search",
            qdrant_memory_collection="meal_search",
        )
    with pytest.raises(ValueError):
        InMemoryChatMemoryIndex(collection_name="meal_search_bge_m3")
    with pytest.raises(ValueError):
        QdrantChatMemoryIndex(object(), collection_name="meal_search_test")

    # Legacy string vs structured HistoryQuery compatibility
    legacy = IntentOutput.model_validate(
        {"intent": "CONVERSATION", "confidence": 1.0, "history_query": "西兰花"}
    )
    assert legacy.history_query == "西兰花"
    coerced = normalize_history_query(legacy.history_query, user_message="其他会话里聊过的")
    assert coerced is not None
    assert coerced.scope == "all_threads"
    assert coerced.keywords == ["西兰花"]

    structured = HistoryQuery(
        keywords=["减脂", "低脂"],
        date_from=date(2026, 12, 1),
        date_to=date(2026, 12, 7),
        meal_name="西兰花",
        scope="all_threads",
        semantic_query="清爽绿叶菜推荐",
    )
    normalized = normalize_history_query(structured)
    assert normalized is not None
    assert normalized.meal_name == "西兰花"
    assert normalized.scope == "all_threads"


@pytest.mark.asyncio
async def test_hybrid_recall_pg_reverification_and_degradation() -> None:
    store = ChatTaskStore.create()
    store.initialize()
    embedder = HashingEmbedder()
    vec_index = InMemoryChatMemoryIndex()
    indexer = ChatMemoryIndexer(vec_index, embedder)
    recorder = InMemoryTraceRecorder()
    try:
        # User 1 has valid turn in thread-other, forgotten turn, trashed thread, and partial turn
        _seed_turn(
            store,
            1,
            "thread-other",
            "t-valid",
            "上回帮我找个爽口绿菜",
            "之前给您配过清炒西兰花，少油高纤维。",
            created_at=datetime(2026, 12, 2, 12, 0, tzinfo=UTC),
            meals=[{"meal_id": 5, "name": "清炒西兰花"}],
        )
        _seed_turn(
            store,
            1,
            "thread-other",
            "t-forgot",
            "以前试过黑咖啡断食",
            "不要盲目断食",
            created_at=datetime(2026, 12, 2, 13, 0, tzinfo=UTC),
        )
        store.forget_turns(1, "thread-other", ["t-forgot"])
        store.append(
            1,
            "thread-other",
            ConversationMessage(
                id="t-partial:user",
                role="user",
                content="中断的请求",
                created_at=datetime(2026, 12, 2, 14, 0, tzinfo=UTC),
            ),
        )
        store.append(
            1,
            "thread-other",
            ConversationMessage(
                id="t-partial:response",
                role="assistant",
                content="未核对半截输出绿菜",
                created_at=datetime(2026, 12, 2, 14, 0, tzinfo=UTC),
                response={"status": "failed", "unverified_partial": True},
            ),
        )
        _seed_turn(
            store,
            1,
            "thread-trashed",
            "t-trashed",
            "回收站里的绿菜讨论",
            "应被回收站拦截",
        )
        store.delete_thread(1, "thread-trashed")
        _seed_turn(store, 2, "thread-user2", "t-u2", "用户2的绿菜", "用户2私密内容")

        # Index valid items normally; unverified_partial assistant message must be skipped.
        await indexer.index_messages(1, "thread-other", store.messages(1, "thread-other", 20, 0))
        indexed_ids = {p.message_id for p in vec_index._points.values()}
        assert "t-partial:response" not in indexed_ids
        iter_ids = {item.message.id for item in store.iter_indexable_messages(user_id=1)}
        assert "t-forgot:user" not in iter_ids
        assert "t-trashed:user" not in iter_ids
        assert "t-partial:response" not in iter_ids

        # Spoofed vector index returning cross-user, forgotten, trashed, partial, AND valid hit
        class _SpoofedIndex(InMemoryChatMemoryIndex):
            async def search(self, vector: list[float], **kwargs: Any) -> list[ChatVectorHit]:
                return [
                    ChatVectorHit(
                        user_id=2,
                        thread_id="thread-user2",
                        turn_id="t-u2",
                        message_id="t-u2:user",
                        score=0.99,
                    ),
                    ChatVectorHit(
                        user_id=1,
                        thread_id="thread-trashed",
                        turn_id="t-trashed",
                        message_id="t-trashed:user",
                        score=0.98,
                    ),
                    ChatVectorHit(
                        user_id=1,
                        thread_id="thread-other",
                        turn_id="t-forgot",
                        message_id="t-forgot:user",
                        score=0.97,
                    ),
                    ChatVectorHit(
                        user_id=1,
                        thread_id="thread-other",
                        turn_id="t-partial",
                        message_id="t-partial:response",
                        score=0.96,
                    ),
                    ChatVectorHit(
                        user_id=1,
                        thread_id="thread-other",
                        turn_id="t-valid",
                        message_id="t-valid:response",
                        score=0.90,
                    ),
                ]

        memory = MemoryNodes(
            BudgetedModelGateway(FakeModelGateway()),
            recorder,
            vector_index=_SpoofedIndex(),
            embedder=embedder,
        )
        memory.history = store

        state = new_agent_state(
            message="以前聊过的那道绿菜叫啥",
            user_id=1,
            thread_id="thread-now",
            turn_id="t-cur",
        )
        state["history_query"] = {
            "keywords": ["绿菜"],
            "date_from": "2026-12-01",
            "date_to": "2026-12-05",
            "scope": "all_threads",
            "semantic_query": "爽口绿菜推荐",
        }
        recalled = await memory.recall(state)
        snippets = recalled["context_snapshot"]["history_recall"]
        assert {s["thread_id"] for s in snippets} == {"thread-other"}
        assert all(s["message_id"].startswith("t-valid:") for s in snippets)
        events = [
            ev
            for ev in recorder.get_trace(state["trace_id"])
            if ev.event_type == "memory.recalled"
        ]
        assert events and events[-1].payload["filtered_candidates"] >= 4

        # Graceful degradation when Qdrant raises TimeoutError
        class _BrokenIndex(InMemoryChatMemoryIndex):
            async def search(self, vector: list[float], **kwargs: Any) -> list[ChatVectorHit]:
                raise TimeoutError("qdrant timeout")

        memory_broken = MemoryNodes(
            BudgetedModelGateway(FakeModelGateway()),
            recorder,
            vector_index=_BrokenIndex(),
            embedder=embedder,
        )
        memory_broken.history = store
        state2 = new_agent_state(
            message="之前推荐的清炒西兰花",
            user_id=1,
            thread_id="thread-now",
            turn_id="t-cur2",
        )
        state2["history_query"] = {"meal_name": "清炒西兰花", "scope": "all_threads"}
        degraded = await memory_broken.recall(state2)
        assert len(degraded["context_snapshot"]["history_recall"]) == 2
        trace2 = recorder.get_trace(state2["trace_id"])
        assert any(ev.event_type == "memory.qdrant_degraded" for ev in trace2)
        assert any(
            ev.event_type == "memory.recalled" and ev.payload["qdrant_degraded"] is True
            for ev in trace2
        )
    finally:
        await indexer.close()
        store.close()
