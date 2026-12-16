"""Private chat-history semantic vector index (Qdrant or InMemory), subordinated to PG."""

from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Sequence
from contextlib import suppress
from typing import TYPE_CHECKING, Any, Literal, Protocol
from uuid import NAMESPACE_URL, uuid5

from pydantic import BaseModel, ConfigDict, Field

from nutripilot.domain.chat_history import (
    ConversationMessage,
    ConversationStore,
    extract_message_meal_names,
    is_message_indexable,
)
from nutripilot.retrieval.ports import Embedder
from nutripilot.tracing import TraceRecorder

if TYPE_CHECKING:
    pass

logger = logging.getLogger(__name__)


def chat_memory_point_id(user_id: int, message_id: str) -> str:
    """Deterministic UUID5 point ID scoped by user and message ID."""

    return str(uuid5(NAMESPACE_URL, f"chat_memory:{user_id}:{message_id}"))


def _cosine(left: Sequence[float], right: Sequence[float]) -> float:
    if len(left) != len(right) or not left:
        return 0.0
    dot = sum(a * b for a, b in zip(left, right, strict=True))
    left_norm = math.sqrt(sum(a * a for a in left))
    right_norm = math.sqrt(sum(b * b for b in right))
    if left_norm == 0 or right_norm == 0:
        return 0.0
    return dot / (left_norm * right_norm)


def _displayed_meal_ids(response: dict[str, Any] | None) -> list[int]:
    if not isinstance(response, dict):
        return []
    ids: list[int] = []
    for item in response.get("recommendations") or []:
        if isinstance(item, dict) and isinstance(item.get("meal_id"), int):
            mid = item["meal_id"]
            if mid not in ids:
                ids.append(mid)
    for option in response.get("personal_meal_options") or []:
        if not isinstance(option, dict):
            continue
        for item in option.get("items") or []:
            if isinstance(item, dict) and isinstance(item.get("meal_id"), int):
                mid = item["meal_id"]
                if mid not in ids:
                    ids.append(mid)
    return ids


class ChatVectorRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: int = Field(gt=0)
    thread_id: str
    turn_id: str
    message_id: str
    role: Literal["user", "assistant"]
    created_at_ts: float
    meal_ids: list[int] = Field(default_factory=list)
    vector: list[float] = Field(default_factory=list)


class ChatVectorHit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: int
    thread_id: str
    turn_id: str
    message_id: str
    score: float


class ChatMemoryVectorIndex(Protocol):
    collection_name: str

    async def ensure_collection(self, vector_size: int) -> None: ...

    async def upsert(self, records: list[ChatVectorRecord]) -> None: ...

    async def delete_messages(self, user_id: int, message_ids: list[str]) -> None: ...

    async def delete_thread(self, thread_id: str, *, user_id: int | None = None) -> None: ...

    async def delete_user(self, user_id: int) -> None: ...

    async def search(
        self,
        vector: list[float],
        *,
        user_id: int,
        thread_id: str | None = None,
        date_from_ts: float | None = None,
        date_to_ts: float | None = None,
        limit: int = 8,
    ) -> list[ChatVectorHit]: ...

    async def reset_collection(self, vector_size: int) -> None: ...

    async def close(self) -> None: ...


class InMemoryChatMemoryIndex:
    """In-memory vector index sharing the exact metadata/filter contract with Qdrant."""

    def __init__(self, *, collection_name: str = "chat_memory_hashing") -> None:
        if not collection_name or collection_name.startswith("meal_search"):
            raise ValueError("Private chat memory collection must be isolated from meal_search")
        self.collection_name = collection_name
        self._points: dict[str, ChatVectorRecord] = {}
        self.vector_size: int | None = None

    async def ensure_collection(self, vector_size: int) -> None:
        self.vector_size = vector_size

    async def upsert(self, records: list[ChatVectorRecord]) -> None:
        for rec in records:
            self._points[chat_memory_point_id(rec.user_id, rec.message_id)] = rec.model_copy(
                deep=True
            )

    async def delete_messages(self, user_id: int, message_ids: list[str]) -> None:
        for mid in message_ids:
            self._points.pop(chat_memory_point_id(user_id, mid), None)

    async def delete_thread(self, thread_id: str, *, user_id: int | None = None) -> None:
        remove_keys = [
            pid
            for pid, rec in self._points.items()
            if rec.thread_id == thread_id and (user_id is None or rec.user_id == user_id)
        ]
        for pid in remove_keys:
            self._points.pop(pid, None)

    async def delete_user(self, user_id: int) -> None:
        remove_keys = [pid for pid, rec in self._points.items() if rec.user_id == user_id]
        for pid in remove_keys:
            self._points.pop(pid, None)

    async def search(
        self,
        vector: list[float],
        *,
        user_id: int,
        thread_id: str | None = None,
        date_from_ts: float | None = None,
        date_to_ts: float | None = None,
        limit: int = 8,
    ) -> list[ChatVectorHit]:
        hits: list[ChatVectorHit] = []
        for rec in self._points.values():
            if rec.user_id != user_id:
                continue
            if thread_id is not None and rec.thread_id != thread_id:
                continue
            if date_from_ts is not None and rec.created_at_ts < date_from_ts:
                continue
            if date_to_ts is not None and rec.created_at_ts > date_to_ts:
                continue
            hits.append(
                ChatVectorHit(
                    user_id=rec.user_id,
                    thread_id=rec.thread_id,
                    turn_id=rec.turn_id,
                    message_id=rec.message_id,
                    score=_cosine(vector, rec.vector),
                )
            )
        hits.sort(key=lambda item: item.score, reverse=True)
        return hits[:limit]

    async def reset_collection(self, vector_size: int) -> None:
        self._points.clear()
        self.vector_size = vector_size

    async def close(self) -> None:
        return None


class QdrantChatMemoryIndex:
    """Private Qdrant collection storing minimal定位 metadata only; PG owns message text."""

    def __init__(self, client: Any, *, collection_name: str) -> None:
        if not collection_name or collection_name.startswith("meal_search"):
            raise ValueError("Private chat memory collection must be isolated from meal_search")
        self.client = client
        self.collection_name = collection_name
        self._ensured_dim: int | None = None

    @classmethod
    def from_url(
        cls,
        url: str,
        *,
        api_key: str | None = None,
        collection_name: str,
    ) -> QdrantChatMemoryIndex:
        try:
            from qdrant_client import AsyncQdrantClient
        except ImportError as exc:
            raise RuntimeError("qdrant-client is required to use QdrantChatMemoryIndex") from exc
        return cls(
            AsyncQdrantClient(url=url, api_key=api_key),
            collection_name=collection_name,
        )

    async def ensure_collection(self, vector_size: int) -> None:
        if self._ensured_dim == vector_size:
            return
        from qdrant_client.models import Distance, PayloadSchemaType, VectorParams

        exists = await self.client.collection_exists(self.collection_name)
        if not exists:
            try:
                await self.client.create_collection(
                    collection_name=self.collection_name,
                    vectors_config=VectorParams(size=vector_size, distance=Distance.COSINE),
                )
            except Exception:
                if not await self.client.collection_exists(self.collection_name):
                    raise
        for field, schema in (
            ("user_id", PayloadSchemaType.INTEGER),
            ("thread_id", PayloadSchemaType.KEYWORD),
            ("created_at_ts", PayloadSchemaType.FLOAT),
        ):
            with suppress(Exception):
                await self.client.create_payload_index(
                    collection_name=self.collection_name,
                    field_name=field,
                    field_schema=schema,
                )
        self._ensured_dim = vector_size

    async def upsert(self, records: list[ChatVectorRecord]) -> None:
        if not records:
            return
        from qdrant_client.models import PointStruct

        points = [
            PointStruct(
                id=chat_memory_point_id(rec.user_id, rec.message_id),
                vector=rec.vector,
                payload={
                    "user_id": rec.user_id,
                    "thread_id": rec.thread_id,
                    "turn_id": rec.turn_id,
                    "message_id": rec.message_id,
                    "role": rec.role,
                    "created_at_ts": rec.created_at_ts,
                    "meal_ids": rec.meal_ids,
                },
            )
            for rec in records
            if rec.vector
        ]
        if points:
            await self.client.upsert(collection_name=self.collection_name, points=points, wait=True)

    async def delete_messages(self, user_id: int, message_ids: list[str]) -> None:
        if not message_ids:
            return
        from qdrant_client.models import PointIdsList

        exists = await self.client.collection_exists(self.collection_name)
        if not exists:
            return
        points: list[str] = [chat_memory_point_id(user_id, mid) for mid in message_ids]
        await self.client.delete(
            collection_name=self.collection_name,
            points_selector=PointIdsList(points=points),
            wait=True,
        )

    async def delete_thread(self, thread_id: str, *, user_id: int | None = None) -> None:
        from qdrant_client.models import FieldCondition, Filter, FilterSelector, MatchValue

        exists = await self.client.collection_exists(self.collection_name)
        if not exists:
            return
        must: list[Any] = [FieldCondition(key="thread_id", match=MatchValue(value=thread_id))]
        if user_id is not None:
            must.append(FieldCondition(key="user_id", match=MatchValue(value=user_id)))
        await self.client.delete(
            collection_name=self.collection_name,
            points_selector=FilterSelector(filter=Filter(must=must)),
            wait=True,
        )

    async def delete_user(self, user_id: int) -> None:
        from qdrant_client.models import FieldCondition, Filter, FilterSelector, MatchValue

        exists = await self.client.collection_exists(self.collection_name)
        if not exists:
            return
        await self.client.delete(
            collection_name=self.collection_name,
            points_selector=FilterSelector(
                filter=Filter(must=[FieldCondition(key="user_id", match=MatchValue(value=user_id))])
            ),
            wait=True,
        )

    async def search(
        self,
        vector: list[float],
        *,
        user_id: int,
        thread_id: str | None = None,
        date_from_ts: float | None = None,
        date_to_ts: float | None = None,
        limit: int = 8,
    ) -> list[ChatVectorHit]:
        from qdrant_client.models import FieldCondition, Filter, MatchValue, Range

        exists = await self.client.collection_exists(self.collection_name)
        if not exists:
            return []
        must: list[Any] = [FieldCondition(key="user_id", match=MatchValue(value=user_id))]
        if thread_id is not None:
            must.append(FieldCondition(key="thread_id", match=MatchValue(value=thread_id)))
        if date_from_ts is not None or date_to_ts is not None:
            must.append(
                FieldCondition(
                    key="created_at_ts",
                    range=Range(gte=date_from_ts, lte=date_to_ts),
                )
            )
        response = await self.client.query_points(
            collection_name=self.collection_name,
            query=vector,
            query_filter=Filter(must=must),
            limit=limit,
            with_payload=True,
        )
        points = getattr(response, "points", response)
        hits: list[ChatVectorHit] = []
        for point in points:
            payload = point.payload or {}
            msg_id = str(payload.get("message_id") or "")
            tid = str(payload.get("thread_id") or "")
            turn_id = str(payload.get("turn_id") or msg_id.rsplit(":", 1)[0])
            owner = int(payload.get("user_id") or 0)
            if not msg_id or not tid or owner <= 0:
                continue
            hits.append(
                ChatVectorHit(
                    user_id=owner,
                    thread_id=tid,
                    turn_id=turn_id,
                    message_id=msg_id,
                    score=float(point.score),
                )
            )
        return hits

    async def reset_collection(self, vector_size: int) -> None:
        self._ensured_dim = None
        if await self.client.collection_exists(self.collection_name):
            await self.client.delete_collection(self.collection_name)
        await self.ensure_collection(vector_size)

    async def close(self) -> None:
        await self.client.close()


class ChatMemoryIndexer:
    """Non-blocking post-commit async indexer with CPU text truncation and concurrency cap."""

    def __init__(
        self,
        vector_index: ChatMemoryVectorIndex,
        embedder: Embedder,
        *,
        recorder: TraceRecorder | None = None,
        max_chars: int = 1000,
        max_concurrency: int = 2,
    ) -> None:
        self.vector_index = vector_index
        self.embedder = embedder
        self.recorder = recorder
        self.max_chars = max_chars
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._tasks: set[asyncio.Task[Any]] = set()

    def build_embedding_text(self, message: ConversationMessage) -> str:
        body = " ".join(message.content.split())[: self.max_chars]
        meals = extract_message_meal_names(message.response)
        if meals:
            suffix = " | 涉及菜品: " + "、".join(meals[:6])
            return f"{body}{suffix[:120]}"
        return body

    async def index_messages(
        self, user_id: int, thread_id: str, messages: list[ConversationMessage]
    ) -> int:
        eligible = [msg for msg in messages if is_message_indexable(msg)]
        if not eligible:
            return 0
        texts = [self.build_embedding_text(msg) for msg in eligible]
        trace_id = next((msg.trace_id for msg in eligible if msg.trace_id), f"index:{thread_id}")
        turn_id = eligible[-1].id.rsplit(":", 1)[0]
        try:
            async with self._semaphore:
                vectors = await self.embedder.embed(texts)
                if not vectors:
                    return 0
                await self.vector_index.ensure_collection(len(vectors[0]))
                records: list[ChatVectorRecord] = []
                for msg, vec in zip(eligible, vectors, strict=True):
                    role: Literal["user", "assistant"] = (
                        "assistant" if msg.role == "assistant" else "user"
                    )
                    records.append(
                        ChatVectorRecord(
                            user_id=user_id,
                            thread_id=thread_id,
                            turn_id=msg.id.rsplit(":", 1)[0],
                            message_id=msg.id,
                            role=role,
                            created_at_ts=msg.created_at.timestamp(),
                            meal_ids=_displayed_meal_ids(msg.response),
                            vector=vec,
                        )
                    )
                await self.vector_index.upsert(records)
                return len(records)
        except Exception as exc:
            logger.warning("Chat memory vector indexing failed: %s", type(exc).__name__)
            if self.recorder is not None:
                self.recorder.record(
                    trace_id=trace_id,
                    thread_id=thread_id,
                    turn_id=turn_id,
                    user_id=user_id,
                    event_type="memory.vector_index_failed",
                    component="ChatMemoryIndexer",
                    payload={"error_type": type(exc).__name__, "count": len(eligible)},
                )
            return 0

    def schedule_index_messages(
        self, user_id: int, thread_id: str, messages: list[ConversationMessage]
    ) -> None:
        if not any(is_message_indexable(msg) for msg in messages):
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(self.index_messages(user_id, thread_id, messages))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def delete_messages(self, user_id: int, message_ids: list[str]) -> None:
        if not message_ids:
            return
        try:
            await self.vector_index.delete_messages(user_id, message_ids)
        except Exception as exc:
            logger.warning("Chat memory vector delete_messages failed: %s", type(exc).__name__)

    async def delete_thread(self, thread_id: str, *, user_id: int | None = None) -> None:
        try:
            await self.vector_index.delete_thread(thread_id, user_id=user_id)
        except Exception as exc:
            logger.warning("Chat memory vector delete_thread failed: %s", type(exc).__name__)

    async def flush(self) -> None:
        pending = list(self._tasks)
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

    async def close(self) -> None:
        pending = list(self._tasks)
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        self._tasks.clear()
        await self.vector_index.close()


async def rebuild_chat_memory_index(
    store: ConversationStore,
    vector_index: ChatMemoryVectorIndex,
    embedder: Embedder,
    *,
    user_id: int | None = None,
    recreate: bool = True,
    batch_size: int = 32,
) -> int:
    """Rebuild Qdrant/InMemory chat memory index strictly from authoritative archive."""

    records = store.iter_indexable_messages(user_id=user_id)
    if user_id is None and recreate:
        await vector_index.reset_collection(embedder.dimension)
    elif user_id is not None:
        await vector_index.delete_user(user_id)
        await vector_index.ensure_collection(embedder.dimension)
    else:
        await vector_index.ensure_collection(embedder.dimension)
    if not records:
        return 0
    indexer = ChatMemoryIndexer(vector_index, embedder)
    indexed = 0
    for start in range(0, len(records), batch_size):
        batch = records[start : start + batch_size]
        texts = [indexer.build_embedding_text(item.message) for item in batch]
        vectors = await embedder.embed(texts)
        if not vectors:
            continue
        await vector_index.ensure_collection(len(vectors[0]))
        payloads: list[ChatVectorRecord] = []
        for item, vec in zip(batch, vectors, strict=True):
            role: Literal["user", "assistant"] = (
                "assistant" if item.message.role == "assistant" else "user"
            )
            payloads.append(
                ChatVectorRecord(
                    user_id=item.user_id,
                    thread_id=item.thread_id,
                    turn_id=item.message.id.rsplit(":", 1)[0],
                    message_id=item.message.id,
                    role=role,
                    created_at_ts=item.message.created_at.timestamp(),
                    meal_ids=_displayed_meal_ids(item.message.response),
                    vector=vec,
                )
            )
        await vector_index.upsert(payloads)
        indexed += len(payloads)
    return indexed
