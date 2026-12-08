"""Small indexed history adapters for the single-instance application."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from threading import Lock

from nutripilot.application.chat_service import ThreadNotFoundError
from nutripilot.application.history import (
    ConversationMessage,
    ConversationSummary,
    HistoryMatch,
    HistorySearchQuery,
    IndexedChatMessage,
    ThreadMemoryMeta,
    is_message_indexable,
    score_structured_message,
)
from nutripilot.infrastructure.run_store import SQLiteRunStore


@dataclass
class _InMemoryThread:
    user_id: int
    items: list[ConversationMessage] = field(default_factory=list)
    next_position: int = 1
    memory_epoch: int = 1
    rebuild_required: bool = False
    forgotten_message_ids: set[str] = field(default_factory=set)
    forgotten_turn_ids: dict[str, str] = field(default_factory=dict)


class InMemoryConversationStore:
    def __init__(self) -> None:
        self._threads: dict[str, _InMemoryThread] = {}
        self._lock = Lock()

    def append(self, user_id: int, thread_id: str, message: ConversationMessage) -> None:
        with self._lock:
            thread = self._threads.setdefault(thread_id, _InMemoryThread(user_id=user_id))
            if thread.user_id != user_id:
                raise PermissionError("Conversation owner mismatch")
            existing = next((item for item in thread.items if item.id == message.id), None)
            if existing:
                if existing.model_dump(exclude={"position"}) != message.model_dump(
                    exclude={"position"},
                ):
                    raise ValueError("Message ID is already occupied by different content")
            else:
                pos = thread.next_position
                thread.next_position += 1
                thread.items.append(message.model_copy(deep=True, update={"position": pos}))

    def list_threads(
        self, user_id: int, query: str, limit: int, offset: int
    ) -> list[ConversationSummary]:
        with self._lock:
            summaries = [
                ConversationSummary(
                    thread_id=thread_id,
                    title=next(
                        (item.content[:80] for item in thread.items if item.role == "user"),
                        "新对话",
                    ),
                    updated_at=thread.items[-1].created_at,
                    message_count=len(thread.items),
                )
                for thread_id, thread in self._threads.items()
                if thread.user_id == user_id
                and thread.items
                and (
                    not query
                    or any(query.casefold() in item.content.casefold() for item in thread.items)
                )
            ]
        return sorted(summaries, key=lambda item: item.updated_at, reverse=True)[
            offset : offset + limit
        ]

    def messages(
        self, user_id: int, thread_id: str, limit: int, offset: int
    ) -> list[ConversationMessage]:
        with self._lock:
            thread = self._threads.get(thread_id)
            if thread is None or thread.user_id != user_id:
                return []
            return [
                item.model_copy(deep=True)
                for index, item in enumerate(thread.items)
                if offset <= index < offset + limit
            ]

    def after_position(
        self, user_id: int, thread_id: str, after: int, limit: int
    ) -> list[ConversationMessage]:
        with self._lock:
            thread = self._threads.get(thread_id)
            if thread is None or thread.user_id != user_id:
                return []
            visible = [
                item.model_copy(deep=True)
                for item in thread.items
                if (item.position or 0) > after and item.id not in thread.forgotten_message_ids
            ]
            return visible[:limit]

    def turn_messages(
        self, user_id: int, thread_id: str, turn_id: str
    ) -> list[ConversationMessage]:
        with self._lock:
            thread = self._threads.get(thread_id)
            if thread is None or thread.user_id != user_id:
                return []
            return [
                item.model_copy(deep=True)
                for item in thread.items
                if item.id.rsplit(":", 1)[0] == turn_id
                and item.id not in thread.forgotten_message_ids
            ]

    def search_messages(
        self, user_id: int, thread_id: str | None, query: str, limit: int
    ) -> list[HistoryMatch]:
        if not query.strip():
            return []
        with self._lock:
            matches = [
                HistoryMatch(thread_id=key, message=message.model_copy(deep=True))
                for key, thread in self._threads.items()
                if thread.user_id == user_id and (thread_id is None or key == thread_id)
                for message in thread.items
                if message.id not in thread.forgotten_message_ids
                and query.casefold() in message.content.casefold()
            ]
        return sorted(matches, key=lambda match: match.message.created_at, reverse=True)[:limit]

    def get_thread_memory_meta(
        self, user_id: int, thread_id: str, *, allow_missing: bool = False
    ) -> ThreadMemoryMeta:
        with self._lock:
            thread = self._threads.get(thread_id)
            if thread is None:
                if allow_missing:
                    return ThreadMemoryMeta(thread_id=thread_id)
                raise ThreadNotFoundError(thread_id)
            if thread.user_id != user_id:
                raise ThreadNotFoundError(thread_id)
            return ThreadMemoryMeta(
                thread_id=thread_id,
                memory_epoch=thread.memory_epoch,
                rebuild_required=thread.rebuild_required,
                forgotten_message_ids=sorted(thread.forgotten_message_ids),
                forgotten_turn_ids=list(dict.fromkeys(thread.forgotten_turn_ids.values())),
            )

    def forget_turns(
        self,
        user_id: int,
        thread_id: str,
        turn_ids: list[str],
        *,
        message_ids: list[str] | None = None,
        reset_summary: bool = False,
        reason: str | None = None,
    ) -> tuple[ThreadMemoryMeta, list[str]]:
        del reason
        turn_set = {item.strip() for item in turn_ids if item.strip()}
        msg_set = {item.strip() for item in (message_ids or []) if item.strip()}
        with self._lock:
            thread = self._threads.get(thread_id)
            if thread is None or thread.user_id != user_id:
                raise ThreadNotFoundError(thread_id)
            newly_forgotten: list[str] = []
            for item in thread.items:
                tid = item.id.rsplit(":", 1)[0]
                if (item.id in msg_set or tid in turn_set or item.id in turn_set) and (
                    item.id not in thread.forgotten_message_ids
                ):
                    thread.forgotten_message_ids.add(item.id)
                    thread.forgotten_turn_ids[item.id] = tid
                    newly_forgotten.append(item.id)
            if newly_forgotten or reset_summary:
                thread.memory_epoch += 1
            meta = ThreadMemoryMeta(
                thread_id=thread_id,
                memory_epoch=thread.memory_epoch,
                rebuild_required=thread.rebuild_required,
                forgotten_message_ids=sorted(thread.forgotten_message_ids),
                forgotten_turn_ids=list(dict.fromkeys(thread.forgotten_turn_ids.values())),
            )
            return meta, newly_forgotten

    def purge_turns(
        self,
        user_id: int,
        thread_id: str,
        turn_ids: list[str],
        *,
        reason: str | None = None,
    ) -> tuple[ThreadMemoryMeta, list[str]]:
        del reason
        turn_set = {item.strip() for item in turn_ids if item.strip()}
        with self._lock:
            thread = self._threads.get(thread_id)
            if thread is None or thread.user_id != user_id:
                raise ThreadNotFoundError(thread_id)
            deleted_ids: list[str] = []
            kept: list[ConversationMessage] = []
            for item in thread.items:
                tid = item.id.rsplit(":", 1)[0]
                if tid in turn_set or item.id in turn_set:
                    deleted_ids.append(item.id)
                    thread.forgotten_message_ids.discard(item.id)
                    thread.forgotten_turn_ids.pop(item.id, None)
                else:
                    kept.append(item)
            thread.items = kept
            if deleted_ids:
                thread.memory_epoch += 1
                thread.rebuild_required = True
            meta = ThreadMemoryMeta(
                thread_id=thread_id,
                memory_epoch=thread.memory_epoch,
                rebuild_required=thread.rebuild_required,
                forgotten_message_ids=sorted(thread.forgotten_message_ids),
                forgotten_turn_ids=list(dict.fromkeys(thread.forgotten_turn_ids.values())),
            )
            return meta, deleted_ids

    def mark_thread_rebuilt(self, user_id: int, thread_id: str, epoch: int) -> None:
        with self._lock:
            thread = self._threads.get(thread_id)
            if thread is None or thread.user_id != user_id:
                raise ThreadNotFoundError(thread_id)
            if thread.memory_epoch == epoch:
                thread.rebuild_required = False

    def search_structured(
        self,
        user_id: int,
        query: HistorySearchQuery,
        *,
        current_thread_id: str | None,
        limit: int = 8,
    ) -> list[HistoryMatch]:
        if query.scope == "current_thread" and current_thread_id is None:
            return []
        with self._lock:
            scored: list[tuple[float, float, int, HistoryMatch]] = []
            for tid, thread in self._threads.items():
                if thread.user_id != user_id:
                    continue
                if query.scope == "current_thread" and tid != current_thread_id:
                    continue
                for msg in thread.items:
                    if msg.id in thread.forgotten_message_ids:
                        continue
                    if (msg.response or {}).get("unverified_partial"):
                        continue
                    score = score_structured_message(msg, query)
                    if score <= 0:
                        continue
                    scored.append(
                        (
                            score,
                            msg.created_at.timestamp(),
                            int(msg.position or 0),
                            HistoryMatch(thread_id=tid, message=msg.model_copy(deep=True)),
                        )
                    )
        scored.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
        return [item[3] for item in scored[:limit]]

    def iter_indexable_messages(
        self, *, user_id: int | None = None, thread_id: str | None = None
    ) -> list[IndexedChatMessage]:
        with self._lock:
            items: list[IndexedChatMessage] = []
            for tid, thread in self._threads.items():
                if user_id is not None and thread.user_id != user_id:
                    continue
                if thread_id is not None and tid != thread_id:
                    continue
                for msg in thread.items:
                    if msg.id in thread.forgotten_message_ids:
                        continue
                    if is_message_indexable(msg):
                        items.append(
                            IndexedChatMessage(
                                user_id=thread.user_id,
                                thread_id=tid,
                                message=msg.model_copy(deep=True),
                            )
                        )
            return items


class SQLiteConversationStore:
    def __init__(self, store: SQLiteRunStore) -> None:
        self.store = store
        with store._connect() as connection:
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS conversations (
                    thread_id TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL,
                    title TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS conversations_owner_date
                    ON conversations(user_id, updated_at DESC);
                CREATE TABLE IF NOT EXISTS conversation_messages (
                    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                    id TEXT UNIQUE NOT NULL,
                    thread_id TEXT NOT NULL,
                    content TEXT NOT NULL,
                    payload TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS messages_thread_sequence
                    ON conversation_messages(thread_id, sequence);
                CREATE TABLE IF NOT EXISTS conversation_forgotten_messages (
                    thread_id TEXT NOT NULL,
                    message_id TEXT NOT NULL,
                    turn_id TEXT NOT NULL,
                    forgotten_at REAL NOT NULL,
                    reason TEXT,
                    PRIMARY KEY (thread_id, message_id)
                );
            """)
            cols = {
                row[1]
                for row in connection.execute("PRAGMA table_info(conversations)").fetchall()
            }
            if "memory_epoch" not in cols:
                connection.execute(
                    "ALTER TABLE conversations ADD COLUMN memory_epoch INTEGER NOT NULL DEFAULT 1"
                )
            if "rebuild_required" not in cols:
                connection.execute(
                    "ALTER TABLE conversations "
                    "ADD COLUMN rebuild_required INTEGER NOT NULL DEFAULT 0"
                )

    def append(self, user_id: int, thread_id: str, message: ConversationMessage) -> None:
        with self.store._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                "INSERT INTO conversations(thread_id, user_id, title, updated_at) "
                "VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
                (thread_id, user_id, message.content[:80], message.created_at.isoformat()),
            )
            owner = connection.execute(
                "SELECT user_id FROM conversations WHERE thread_id=?", (thread_id,)
            ).fetchone()
            if not owner or owner[0] != user_id:
                raise PermissionError("Conversation owner mismatch")
            existing = connection.execute(
                "SELECT thread_id,payload FROM conversation_messages WHERE id=?", (message.id,),
            ).fetchone()
            if existing:
                if existing[0] != thread_id or ConversationMessage.model_validate_json(
                    existing[1],
                ).model_dump(exclude={"position"}) != message.model_dump(exclude={"position"}):
                    raise ValueError("Message ID is already occupied by different content")
                return
            inserted = connection.execute(
                "INSERT INTO conversation_messages(id, thread_id, content, payload) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(id) DO NOTHING",
                (message.id, thread_id, message.content, message.model_dump_json()),
            )
            if inserted.rowcount:
                connection.execute(
                    "UPDATE conversations SET updated_at=? WHERE thread_id=?",
                    (message.created_at.isoformat(), thread_id),
                )

    def list_threads(
        self, user_id: int, query: str, limit: int, offset: int
    ) -> list[ConversationSummary]:
        escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        with self.store._connect() as connection:
            rows = connection.execute(
                "SELECT c.thread_id, c.title, c.updated_at, COUNT(m.id) "
                "FROM conversations c JOIN conversation_messages m ON m.thread_id=c.thread_id "
                "WHERE c.user_id=? AND (?='' OR EXISTS (SELECT 1 FROM conversation_messages s "
                "WHERE s.thread_id=c.thread_id AND s.content LIKE ? ESCAPE '\\')) "
                "GROUP BY c.thread_id ORDER BY c.updated_at DESC, c.thread_id LIMIT ? OFFSET ?",
                (user_id, query, f"%{escaped}%", limit, offset),
            ).fetchall()
        return [
            ConversationSummary(
                thread_id=row[0], title=row[1], updated_at=row[2], message_count=row[3]
            )
            for row in rows
        ]

    def messages(
        self, user_id: int, thread_id: str, limit: int, offset: int
    ) -> list[ConversationMessage]:
        with self.store._connect() as connection:
            rows = connection.execute(
                "SELECT m.payload, m.sequence FROM conversation_messages m "
                "JOIN conversations c ON c.thread_id=m.thread_id "
                "WHERE c.user_id=? AND c.thread_id=? ORDER BY m.sequence LIMIT ? OFFSET ?",
                (user_id, thread_id, limit, offset),
            ).fetchall()
        return [
            ConversationMessage.model_validate_json(row[0]).model_copy(
                update={"position": row[1]}
            )
            for row in rows
        ]

    def turn_messages(
        self, user_id: int, thread_id: str, turn_id: str
    ) -> list[ConversationMessage]:
        with self.store._connect() as connection:
            rows = connection.execute(
                "SELECT m.payload,m.sequence FROM conversation_messages m "
                "JOIN conversations c ON c.thread_id=m.thread_id "
                "WHERE c.user_id=? AND c.thread_id=? AND (m.id=? OR substr(m.id,1,?)=?) "
                "AND NOT EXISTS (SELECT 1 FROM conversation_forgotten_messages f "
                "WHERE f.thread_id=m.thread_id AND f.message_id=m.id) "
                "ORDER BY m.sequence",
                (user_id, thread_id, turn_id, len(turn_id) + 1, turn_id + ":"),
            ).fetchall()
        return [
            item.model_copy(update={"position": row[1]})
            for row in rows
            if (item := ConversationMessage.model_validate_json(row[0])).id.rsplit(":", 1)[0]
            == turn_id
        ]

    def after_position(
        self, user_id: int, thread_id: str, after: int, limit: int
    ) -> list[ConversationMessage]:
        with self.store._connect() as connection:
            rows = connection.execute(
                "SELECT m.payload, m.sequence FROM conversation_messages m "
                "JOIN conversations c ON c.thread_id=m.thread_id "
                "WHERE c.user_id=? AND c.thread_id=? AND m.sequence>? "
                "AND NOT EXISTS (SELECT 1 FROM conversation_forgotten_messages f "
                "WHERE f.thread_id=m.thread_id AND f.message_id=m.id) "
                "ORDER BY m.sequence LIMIT ?",
                (user_id, thread_id, after, limit),
            ).fetchall()
        return [
            ConversationMessage.model_validate_json(row[0]).model_copy(
                update={"position": row[1]}
            )
            for row in rows
        ]

    def search_messages(
        self, user_id: int, thread_id: str | None, query: str, limit: int
    ) -> list[HistoryMatch]:
        if not query.strip():
            return []
        escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        with self.store._connect() as connection:
            rows = connection.execute(
                "SELECT c.thread_id,m.payload,m.sequence FROM conversation_messages m "
                "JOIN conversations c ON c.thread_id=m.thread_id "
                "WHERE c.user_id=? AND (? IS NULL OR c.thread_id=?) "
                "AND NOT EXISTS (SELECT 1 FROM conversation_forgotten_messages f "
                "WHERE f.thread_id=m.thread_id AND f.message_id=m.id) "
                "AND m.content LIKE ? ESCAPE '\\' ORDER BY m.sequence DESC LIMIT ?",
                (user_id, thread_id, thread_id, f"%{escaped}%", limit),
            ).fetchall()
        return [
            HistoryMatch(
                thread_id=row[0],
                message=ConversationMessage.model_validate_json(
                    row[1],
                ).model_copy(update={"position": row[2]}),
            )
            for row in rows
        ]

    @staticmethod
    def _read_meta(connection: object, thread_id: str) -> ThreadMemoryMeta:
        import sqlite3

        assert isinstance(connection, sqlite3.Connection)
        row = connection.execute(
            "SELECT memory_epoch, rebuild_required FROM conversations WHERE thread_id=?",
            (thread_id,),
        ).fetchone()
        forgotten = connection.execute(
            "SELECT message_id, turn_id FROM conversation_forgotten_messages "
            "WHERE thread_id=? ORDER BY forgotten_at, message_id",
            (thread_id,),
        ).fetchall()
        return ThreadMemoryMeta(
            thread_id=thread_id,
            memory_epoch=int(row[0]) if row else 1,
            rebuild_required=bool(row[1]) if row else False,
            forgotten_message_ids=[str(item[0]) for item in forgotten],
            forgotten_turn_ids=list(dict.fromkeys(str(item[1]) for item in forgotten)),
        )

    def get_thread_memory_meta(
        self, user_id: int, thread_id: str, *, allow_missing: bool = False
    ) -> ThreadMemoryMeta:
        with self.store._connect() as connection:
            owner = connection.execute(
                "SELECT user_id FROM conversations WHERE thread_id=?", (thread_id,)
            ).fetchone()
            if owner is None:
                if allow_missing:
                    return ThreadMemoryMeta(thread_id=thread_id)
                raise ThreadNotFoundError(thread_id)
            if int(owner[0]) != user_id:
                raise ThreadNotFoundError(thread_id)
            return self._read_meta(connection, thread_id)

    def forget_turns(
        self,
        user_id: int,
        thread_id: str,
        turn_ids: list[str],
        *,
        message_ids: list[str] | None = None,
        reset_summary: bool = False,
        reason: str | None = None,
    ) -> tuple[ThreadMemoryMeta, list[str]]:
        now = time.time()
        turn_set = {item.strip() for item in turn_ids if item.strip()}
        msg_set = {item.strip() for item in (message_ids or []) if item.strip()}
        with self.store._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            owner = connection.execute(
                "SELECT user_id FROM conversations WHERE thread_id=?", (thread_id,)
            ).fetchone()
            if not owner or int(owner[0]) != user_id:
                raise ThreadNotFoundError(thread_id)
            msg_rows = connection.execute(
                "SELECT id FROM conversation_messages WHERE thread_id=? ORDER BY sequence",
                (thread_id,),
            ).fetchall()
            existing = {
                str(r[0])
                for r in connection.execute(
                    "SELECT message_id FROM conversation_forgotten_messages WHERE thread_id=?",
                    (thread_id,),
                ).fetchall()
            }
            newly_forgotten: list[str] = []
            for (raw_id,) in msg_rows:
                mid = str(raw_id)
                tid = mid.rsplit(":", 1)[0]
                if (mid in msg_set or tid in turn_set or mid in turn_set) and mid not in existing:
                    connection.execute(
                        "INSERT INTO conversation_forgotten_messages"
                        "(thread_id,message_id,turn_id,forgotten_at,reason) VALUES (?,?,?,?,?)",
                        (thread_id, mid, tid, now, reason),
                    )
                    newly_forgotten.append(mid)
            if newly_forgotten or reset_summary:
                connection.execute(
                    "UPDATE conversations SET memory_epoch=memory_epoch+1 WHERE thread_id=?",
                    (thread_id,),
                )
            return self._read_meta(connection, thread_id), newly_forgotten

    def purge_turns(
        self,
        user_id: int,
        thread_id: str,
        turn_ids: list[str],
        *,
        reason: str | None = None,
    ) -> tuple[ThreadMemoryMeta, list[str]]:
        del reason
        turn_set = {item.strip() for item in turn_ids if item.strip()}
        with self.store._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            owner = connection.execute(
                "SELECT user_id FROM conversations WHERE thread_id=?", (thread_id,)
            ).fetchone()
            if not owner or int(owner[0]) != user_id:
                raise ThreadNotFoundError(thread_id)
            msg_rows = connection.execute(
                "SELECT id FROM conversation_messages WHERE thread_id=? ORDER BY sequence",
                (thread_id,),
            ).fetchall()
            deleted_ids: list[str] = []
            for (raw_id,) in msg_rows:
                mid = str(raw_id)
                tid = mid.rsplit(":", 1)[0]
                if tid in turn_set or mid in turn_set:
                    deleted_ids.append(mid)
                    connection.execute(
                        "DELETE FROM conversation_forgotten_messages "
                        "WHERE thread_id=? AND message_id=?",
                        (thread_id, mid),
                    )
                    connection.execute(
                        "DELETE FROM conversation_messages WHERE thread_id=? AND id=?",
                        (thread_id, mid),
                    )
            if deleted_ids:
                connection.execute(
                    "UPDATE conversations SET memory_epoch=memory_epoch+1, rebuild_required=1 "
                    "WHERE thread_id=?",
                    (thread_id,),
                )
            return self._read_meta(connection, thread_id), deleted_ids

    def mark_thread_rebuilt(self, user_id: int, thread_id: str, epoch: int) -> None:
        with self.store._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            owner = connection.execute(
                "SELECT user_id FROM conversations WHERE thread_id=?", (thread_id,)
            ).fetchone()
            if not owner or int(owner[0]) != user_id:
                raise ThreadNotFoundError(thread_id)
            connection.execute(
                "UPDATE conversations SET rebuild_required=0 WHERE thread_id=? AND memory_epoch=?",
                (thread_id, epoch),
            )

    def search_structured(
        self,
        user_id: int,
        query: HistorySearchQuery,
        *,
        current_thread_id: str | None,
        limit: int = 8,
    ) -> list[HistoryMatch]:
        if query.scope == "current_thread" and current_thread_id is None:
            return []
        target_thread = current_thread_id if query.scope == "current_thread" else None
        with self.store._connect() as connection:
            rows = connection.execute(
                "SELECT c.thread_id, m.payload, m.sequence "
                "FROM conversation_messages m "
                "JOIN conversations c ON c.thread_id=m.thread_id "
                "WHERE c.user_id=? AND (? IS NULL OR c.thread_id=?) "
                "AND NOT EXISTS (SELECT 1 FROM conversation_forgotten_messages f "
                "WHERE f.thread_id=m.thread_id AND f.message_id=m.id) "
                "ORDER BY m.sequence DESC",
                (user_id, target_thread, target_thread),
            ).fetchall()
        scored: list[tuple[float, float, int, HistoryMatch]] = []
        for tid, payload, seq in rows:
            msg = ConversationMessage.model_validate_json(payload).model_copy(
                update={"position": int(seq)}
            )
            if (msg.response or {}).get("unverified_partial"):
                continue
            score = score_structured_message(msg, query)
            if score <= 0:
                continue
            scored.append(
                (
                    score,
                    msg.created_at.timestamp(),
                    int(seq),
                    HistoryMatch(thread_id=str(tid), message=msg),
                )
            )
        scored.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
        return [item[3] for item in scored[:limit]]

    def iter_indexable_messages(
        self, *, user_id: int | None = None, thread_id: str | None = None
    ) -> list[IndexedChatMessage]:
        with self.store._connect() as connection:
            rows = connection.execute(
                "SELECT c.user_id, c.thread_id, m.payload, m.sequence "
                "FROM conversation_messages m "
                "JOIN conversations c ON c.thread_id=m.thread_id "
                "WHERE (? IS NULL OR c.user_id=?) AND (? IS NULL OR c.thread_id=?) "
                "AND NOT EXISTS (SELECT 1 FROM conversation_forgotten_messages f "
                "WHERE f.thread_id=m.thread_id AND f.message_id=m.id) "
                "ORDER BY c.user_id, c.thread_id, m.sequence",
                (user_id, user_id, thread_id, thread_id),
            ).fetchall()
        items: list[IndexedChatMessage] = []
        for owner, tid, payload, seq in rows:
            msg = ConversationMessage.model_validate_json(payload).model_copy(
                update={"position": int(seq)}
            )
            if is_message_indexable(msg):
                items.append(
                    IndexedChatMessage(user_id=int(owner), thread_id=str(tid), message=msg)
                )
        return items
