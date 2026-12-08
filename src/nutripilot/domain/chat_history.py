"""Domain read models, structured history queries, and thread-lifecycle errors."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field


class ThreadNotFoundError(LookupError):
    pass


class InvalidConfirmationStateError(ValueError):
    pass


class ThreadBusyError(RuntimeError):
    pass


class ConversationMessage(BaseModel):
    id: str
    role: Literal["user", "assistant", "system"]
    content: str
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    trace_id: str | None = None
    response: dict[str, Any] | None = None
    position: int | None = Field(default=None, ge=1)


class ConversationSummary(BaseModel):
    thread_id: str
    title: str
    updated_at: datetime
    message_count: int
    run_status: str | None = None
    deleted_at: datetime | None = None
    expires_at: datetime | None = None


class HistoryMatch(BaseModel):
    thread_id: str
    message: ConversationMessage


class HistorySearchQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    keywords: list[str] = Field(default_factory=list, max_length=6)
    date_from: date | None = None
    date_to: date | None = None
    meal_name: str | None = Field(default=None, max_length=80)
    scope: Literal["current_thread", "all_threads"] = "current_thread"
    semantic_query: str | None = Field(default=None, max_length=200)


class ThreadMemoryMeta(BaseModel):
    model_config = ConfigDict(extra="forbid")

    thread_id: str
    memory_epoch: int = Field(default=1, ge=1)
    rebuild_required: bool = False
    forgotten_message_ids: list[str] = Field(default_factory=list)
    forgotten_turn_ids: list[str] = Field(default_factory=list)


class ThreadTurnOverview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    turn_id: str
    user_excerpt: str = ""
    assistant_excerpt: str = ""
    created_at: datetime
    forgotten: bool = False
    message_ids: list[str] = Field(default_factory=list)


class IndexedChatMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: int
    thread_id: str
    message: ConversationMessage


class ConversationStore(Protocol):
    def append(self, user_id: int, thread_id: str, message: ConversationMessage) -> None: ...

    def list_threads(
        self, user_id: int, query: str, limit: int, offset: int
    ) -> list[ConversationSummary]: ...

    def messages(
        self, user_id: int, thread_id: str, limit: int, offset: int
    ) -> list[ConversationMessage]: ...

    def after_position(
        self, user_id: int, thread_id: str, after: int, limit: int
    ) -> list[ConversationMessage]: ...

    def turn_messages(
        self, user_id: int, thread_id: str, turn_id: str
    ) -> list[ConversationMessage]: ...

    def search_messages(
        self, user_id: int, thread_id: str | None, query: str, limit: int
    ) -> list[HistoryMatch]: ...

    def get_thread_memory_meta(
        self, user_id: int, thread_id: str, *, allow_missing: bool = False
    ) -> ThreadMemoryMeta: ...

    def forget_turns(
        self,
        user_id: int,
        thread_id: str,
        turn_ids: list[str],
        *,
        message_ids: list[str] | None = None,
        reset_summary: bool = False,
        reason: str | None = None,
    ) -> tuple[ThreadMemoryMeta, list[str]]: ...

    def purge_turns(
        self,
        user_id: int,
        thread_id: str,
        turn_ids: list[str],
        *,
        reason: str | None = None,
    ) -> tuple[ThreadMemoryMeta, list[str]]: ...

    def mark_thread_rebuilt(self, user_id: int, thread_id: str, epoch: int) -> None: ...

    def search_structured(
        self,
        user_id: int,
        query: HistorySearchQuery,
        *,
        current_thread_id: str | None,
        limit: int = 8,
    ) -> list[HistoryMatch]: ...

    def iter_indexable_messages(
        self, *, user_id: int | None = None, thread_id: str | None = None
    ) -> list[IndexedChatMessage]: ...


def extract_message_meal_names(response: dict[str, Any] | None) -> list[str]:
    """Extract unique displayed dish names from a persisted assistant response."""

    if not isinstance(response, dict):
        return []
    names: list[str] = []
    for item in response.get("recommendations") or []:
        if isinstance(item, dict) and item.get("name"):
            name = str(item["name"]).strip()
            if name and name not in names:
                names.append(name)
    for option in response.get("personal_meal_options") or []:
        if not isinstance(option, dict):
            continue
        for item in option.get("items") or []:
            if isinstance(item, dict) and item.get("name"):
                name = str(item["name"]).strip()
                if name and name not in names:
                    names.append(name)
    return names


def is_message_indexable(message: ConversationMessage) -> bool:
    """Only non-empty user/assistant archive messages without unverified_partial enter vectors."""

    return (
        message.role in {"user", "assistant"}
        and bool(message.content.strip())
        and not bool((message.response or {}).get("unverified_partial"))
    )


def score_structured_message(
    message: ConversationMessage,
    query: HistorySearchQuery,
    *,
    meal_names: list[str] | None = None,
) -> float:
    """Deterministically check structured filters and return relevance score (0 if excluded)."""

    msg_date = message.created_at.date()
    if query.date_from is not None and msg_date < query.date_from:
        return 0.0
    if query.date_to is not None and msg_date > query.date_to:
        return 0.0
    content_cf = message.content.casefold()
    resolved_meals = (
        meal_names if meal_names is not None else extract_message_meal_names(message.response)
    )
    meals_cf = " ".join(resolved_meals).casefold()
    score = 0.0
    if query.meal_name:
        target = query.meal_name.strip().casefold()
        if not target or (target not in meals_cf and target not in content_cf):
            return 0.0
        score += 3.0 if target in meals_cf else 2.0
    if query.keywords:
        hits = sum(
            1
            for kw in query.keywords
            if kw.strip()
            and (kw.strip().casefold() in content_cf or kw.strip().casefold() in meals_cf)
        )
        if hits == 0 and not query.meal_name:
            return 0.0
        score += float(hits) * 1.5
    elif query.date_from is not None or query.date_to is not None:
        score += 1.0
    elif query.semantic_query:
        sem = query.semantic_query.strip().casefold()
        if sem and (sem in content_cf or sem in meals_cf):
            score += 1.0
    return score
