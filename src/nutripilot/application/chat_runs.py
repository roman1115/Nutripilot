"""Submission and reconnect semantics independent of an HTTP connection."""

from __future__ import annotations

import asyncio
import logging
import time
from collections import OrderedDict
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any, cast
from uuid import uuid4

from nutripilot.agent.state import AgentState
from nutripilot.application.chat_service import (
    ChatService,
    InvalidConfirmationStateError,
)
from nutripilot.application.history import ConversationMessage, ThreadTurnOverview
from nutripilot.domain.extensions import RunOptions
from nutripilot.infrastructure.chat_tasks import TERMINAL, ChatTaskStore

logger = logging.getLogger(__name__)


class ChatRunService:
    def __init__(self, chat: ChatService, store: ChatTaskStore, max_queued: int = 20) -> None:
        self.chat = chat
        self.store = store
        self.max_queued = max_queued

    async def delete_thread(self, user_id: int, thread_id: str) -> None:
        await asyncio.to_thread(self.store.delete_thread, user_id, thread_id)
        if self.chat.memory_indexer is not None:
            await self.chat.memory_indexer.delete_thread(thread_id, user_id=user_id)

    async def restore_thread(self, user_id: int, thread_id: str) -> None:
        await asyncio.to_thread(self.store.restore_thread, user_id, thread_id)
        if self.chat.memory_indexer is not None:
            items = await asyncio.to_thread(
                self.store.iter_indexable_messages, user_id=user_id, thread_id=thread_id
            )
            if items:
                self.chat.memory_indexer.schedule_index_messages(
                    user_id, thread_id, [item.message for item in items]
                )

    async def purge_expired_threads(self) -> None:
        for thread_id in await asyncio.to_thread(self.store.claim_expired_threads):
            try:
                owner = await asyncio.to_thread(self.store.thread_owner, thread_id)
                await self.chat.graph.compiled.checkpointer.adelete_thread(thread_id)
                if self.chat.memory_indexer is not None:
                    await self.chat.memory_indexer.delete_thread(thread_id, user_id=owner)
                await asyncio.to_thread(self.store.purge_thread, thread_id)
            except Exception:
                logger.exception("Expired conversation cleanup failed: %s", thread_id)

    async def get_thread_memory(self, user_id: int, thread_id: str) -> dict[str, Any]:
        meta = await asyncio.to_thread(self.store.get_thread_memory_meta, user_id, thread_id)
        msgs = await asyncio.to_thread(self.store.messages, user_id, thread_id, 500, 0)
        forgotten_set = set(meta.forgotten_message_ids)
        groups: OrderedDict[str, list[ConversationMessage]] = OrderedDict()
        for msg in msgs:
            tid = msg.id.rsplit(":", 1)[0]
            groups.setdefault(tid, []).append(msg)
        turns: list[ThreadTurnOverview] = []
        for tid, group in groups.items():
            user_msg = next((m for m in group if m.role == "user"), None)
            assistant_msg = next((m for m in reversed(group) if m.role == "assistant"), None)
            msg_ids = [m.id for m in group]
            turns.append(
                ThreadTurnOverview(
                    turn_id=tid,
                    user_excerpt=(user_msg.content[:120] if user_msg else ""),
                    assistant_excerpt=(assistant_msg.content[:120] if assistant_msg else ""),
                    created_at=group[0].created_at,
                    forgotten=all(mid in forgotten_set for mid in msg_ids),
                    message_ids=msg_ids,
                )
            )
        summary: dict[str, Any] = {"entries": [], "stale": False}
        checkpoint_state = await self.chat.graph.aget_state(self.chat._config(thread_id))
        if checkpoint_state and checkpoint_state.get("user_id") == user_id:
            raw_summary = dict(checkpoint_state.get("memory_summary") or {})
            state_epoch = int(checkpoint_state.get("memory_epoch") or 1)
            stale = meta.rebuild_required or state_epoch < meta.memory_epoch
            if raw_summary.get("entries") and not stale:
                summary = {**raw_summary, "stale": False}
            elif raw_summary.get("entries") and stale:
                summary = {"entries": [], "stale": True}
        return {
            "thread_id": thread_id,
            "memory_epoch": meta.memory_epoch,
            "rebuild_required": meta.rebuild_required,
            "summary": summary,
            "forgotten_turn_ids": meta.forgotten_turn_ids,
            "forgotten_message_ids": meta.forgotten_message_ids,
            "turns": [turn.model_dump(mode="json") for turn in turns],
        }

    async def forget_turns(
        self,
        user_id: int,
        thread_id: str,
        *,
        turn_ids: list[str],
        message_ids: list[str] | None = None,
        reset_summary: bool = False,
        reason: str | None = None,
    ) -> dict[str, Any]:
        meta, affected = await asyncio.to_thread(
            self.store.forget_turns,
            user_id,
            thread_id,
            turn_ids,
            message_ids=message_ids,
            reset_summary=reset_summary,
            reason=reason,
        )
        if affected and self.chat.memory_indexer is not None:
            await self.chat.memory_indexer.delete_messages(user_id, affected)
        snapshot = await self.get_thread_memory(user_id, thread_id)
        snapshot["memory_epoch"] = meta.memory_epoch
        snapshot["affected_message_ids"] = affected
        return snapshot

    async def purge_turns(
        self,
        user_id: int,
        thread_id: str,
        *,
        turn_ids: list[str],
        reason: str | None = None,
    ) -> dict[str, Any]:
        meta, deleted = await asyncio.to_thread(
            self.store.purge_turns,
            user_id,
            thread_id,
            turn_ids,
            reason=reason,
        )
        if deleted:
            await self.chat.graph.compiled.checkpointer.adelete_thread(thread_id)
            if self.chat.memory_indexer is not None:
                await self.chat.memory_indexer.delete_messages(user_id, deleted)
        snapshot = await self.get_thread_memory(user_id, thread_id)
        snapshot["memory_epoch"] = meta.memory_epoch
        snapshot["rebuild_required"] = meta.rebuild_required
        snapshot["purged_message_ids"] = deleted
        return snapshot

    async def submit(
        self,
        *,
        user_id: int,
        thread_id: str,
        message: str = "",
        request_key: str,
        approved: bool | None = None,
        confirmation_id: str | None = None,
        preview_version: int | None = None,
        content_hash: str | None = None,
        run_options: RunOptions | dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        kind = "chat" if approved is None else "confirmation"
        normalized_options = (
            run_options
            if isinstance(run_options, RunOptions)
            else RunOptions.model_validate(run_options or {})
        )
        options_payload = normalized_options.model_dump(mode="json")
        has_custom_options = (
            normalized_options.web_research_mode != "off"
            or bool(normalized_options.enabled_mcp_tools)
            or bool(normalized_options.enabled_subagents)
        )
        hash_body: dict[str, Any] = {
            "thread": thread_id,
            "message": message.strip(),
            "kind": kind,
            "approved": approved,
            "confirmation_id": confirmation_id,
            "preview_version": preview_version,
            "content_hash": content_hash,
        }
        if has_custom_options:
            hash_body["run_options"] = options_payload
        request_hash = self.store.request_hash(hash_body)
        existing = await asyncio.to_thread(
            self.store.find_request, user_id, request_key, request_hash
        )
        if existing:
            return existing
        run_id = str(uuid4())
        if approved is None:
            state, _ = await self.chat._prepare_turn(
                user_id=user_id,
                thread_id=thread_id,
                message=message,
                persist=False,
                run_options=normalized_options,
            )
            history = ConversationMessage(
                id=f"{state['turn_id']}:user", role="user", content=message.strip()
            )
        else:
            previous = await self.chat.get_thread(user_id=user_id, thread_id=thread_id)
            calls = previous.get("pending_tool_calls", [])
            diet_ref = previous.get("pending_diet_preview_ref")
            if diet_ref:
                await self.chat.validate_diet_confirmation(
                    previous,
                    confirmation_id=confirmation_id,
                    preview_version=preview_version,
                    content_hash=content_hash,
                )
            if (
                previous.get("phase") != "AWAITING_CONFIRMATION"
                or not confirmation_id
                or (
                    not diet_ref
                    and confirmation_id not in {str(call.get("call_id")) for call in calls}
                )
            ):
                raise InvalidConfirmationStateError("确认已失效，请重新读取当前预览。")
            state = AgentState(
                thread_id=thread_id,
                turn_id=previous["turn_id"],
                trace_id=previous["trace_id"],
                user_id=user_id,
                phase="AWAITING_CONFIRMATION",
                confirmation_decision=approved,
                response_kind="confirmation",
                response_created_at=0,
                memory_finalized_run_id=None,
            )
            history = ConversationMessage(
                id=f"{previous['turn_id']}:decision",
                role="system",
                content="已确认操作。" if approved else "已拒绝本次写入操作。",
            )
        state["run_id"] = run_id
        submitted = await asyncio.to_thread(
            self.store.submit,
            user_id=user_id,
            thread_id=thread_id,
            request_key=request_key,
            request_hash=request_hash,
            state=cast("dict[str, Any]", state),
            kind=kind,
            message=history,
            max_queued=self.max_queued,
            run_options=options_payload if approved is None else None,
        )
        if approved is None and self.chat.memory_indexer is not None:
            self.chat.memory_indexer.schedule_index_messages(user_id, thread_id, [history])
        return submitted

    async def subscribe(
        self, run_id: str, user_id: int, after: int = 0
    ) -> AsyncIterator[dict[str, Any]]:
        last_sent_at = time.monotonic()
        while True:
            events = await asyncio.to_thread(self.store.events, run_id, user_id, after)
            for event in events:
                after = event["id"]
                last_sent_at = time.monotonic()
                yield event
            status = await asyncio.to_thread(self.store.get, run_id, user_id)
            if status["status"] in TERMINAL and after >= status["last_event"]:
                return
            if events:
                continue
            now = time.monotonic()
            if now - last_sent_at >= 1.0:
                last_sent_at = now
                yield {"type": "heartbeat", "data": {}, "id": after}
            await asyncio.sleep(0.25 if status["status"] == "queued" else 0.1)

    async def wait(self, run: dict[str, Any], user_id: int) -> AgentState:
        async for _ in self.subscribe(run["id"], user_id):
            pass
        state = await asyncio.to_thread(self.store.final_state, run["id"], user_id)
        return cast("AgentState", state)


def response_message(state: AgentState, kind: str, created_at: float) -> ConversationMessage:
    response = state.get("final_response") or {}
    return ConversationMessage(
        id=f"{state['turn_id']}:{'confirmation' if kind == 'confirmation' else 'response'}",
        role="assistant",
        content=str(
            response.get("message")
            or (
                "计划已准备，请核对后确认。"
                if state.get("requires_confirmation")
                else "本轮请求已结束。"
            )
        ),
        created_at=datetime.fromtimestamp(state.get("response_created_at") or created_at, UTC),
        trace_id=state["trace_id"],
        response=response,
    )
