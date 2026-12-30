# -*- coding: utf-8 -*-
"""SQLite 持久化：会话、消息、摘要与压缩状态。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import sqlite3
import threading

from .text import normalize_chat_key

MAX_CONTENT_CHARS = 10000
MAX_CONTEXT_MESSAGE_CHARS = 4000

_SCHEMA = """
CREATE TABLE IF NOT EXISTS chats (
    chat_key TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT '',
    chat_type TEXT,
    summary TEXT NOT NULL DEFAULT '',
    summary_updated_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    last_write_at TEXT NOT NULL,
    compress_fail_count INTEGER NOT NULL DEFAULT 0,
    next_retry_at TEXT
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_key TEXT NOT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL DEFAULT '',
    sender TEXT NOT NULL DEFAULT '',
    ts TEXT NOT NULL DEFAULT '',
    message_id TEXT NOT NULL DEFAULT '',
    reply_id TEXT NOT NULL DEFAULT '',
    item_id TEXT NOT NULL DEFAULT '',
    part_index INTEGER NOT NULL DEFAULT 0,
    app_id TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_messages_message_id
    ON messages(chat_key, message_id) WHERE message_id <> '';
CREATE UNIQUE INDEX IF NOT EXISTS ux_messages_reply
    ON messages(chat_key, reply_id, item_id, part_index) WHERE reply_id <> '';
CREATE INDEX IF NOT EXISTS ix_messages_chat_id ON messages(chat_key, id);
"""


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


class MemoryStore:
    """所有读写串行化；服务是多线程的，压缩线程也共用这一把锁。"""

    def __init__(self, path: str | Path, busy_timeout_ms: int = 5000):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            str(self.path),
            timeout=busy_timeout_ms / 1000.0,
            check_same_thread=False,
        )
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute(
                f"PRAGMA busy_timeout={int(busy_timeout_ms)}"
            )
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ---------- 写入 ----------

    def append(
        self,
        chat: str,
        *,
        role: str,
        content: str,
        title: str = "",
        chat_type: str | None = None,
        sender: str = "",
        ts: str = "",
        message_id: str = "",
        reply_id: str = "",
        item_id: str = "",
        part_index: int = 0,
        app_id: str = "",
        source: str = "",
    ) -> dict:
        key = self._key(chat)
        now = now_iso()
        text = (content or "")[:MAX_CONTENT_CHARS]
        with self._lock, self._conn:
            self._ensure_chat(key, title, chat_type, now)
            cursor = self._conn.execute(
                """
                INSERT OR IGNORE INTO messages (
                    chat_key, role, content, sender, ts, message_id,
                    reply_id, item_id, part_index, app_id, source, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    key,
                    role,
                    text,
                    sender or "",
                    ts or "",
                    message_id or "",
                    reply_id or "",
                    item_id or "",
                    int(part_index or 0),
                    app_id or "",
                    source or "",
                    now,
                ),
            )
            inserted = cursor.rowcount > 0
            if inserted:
                self._conn.execute(
                    "UPDATE chats SET updated_at=?, last_write_at=? "
                    "WHERE chat_key=?",
                    (now, now, key),
                )
        return {
            "ok": True,
            "chat": key,
            "duplicate": not inserted,
            "id": cursor.lastrowid if inserted else 0,
        }

    def import_snapshot(
        self,
        chat: str,
        *,
        messages: list[dict],
        summary: str = "",
        title: str = "",
        chat_type: str | None = None,
    ) -> dict:
        key = self._key(chat)
        now = now_iso()
        inserted = 0
        with self._lock, self._conn:
            self._ensure_chat(key, title, chat_type, now)
            for item in messages:
                role = item.get("role")
                if role not in ("user", "assistant"):
                    continue
                cursor = self._conn.execute(
                    """
                    INSERT OR IGNORE INTO messages (
                        chat_key, role, content, sender, ts, message_id,
                        reply_id, item_id, part_index, app_id, source,
                        created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        key,
                        role,
                        str(item.get("content") or "")[:MAX_CONTENT_CHARS],
                        str(item.get("sender") or ""),
                        str(item.get("ts") or ""),
                        str(item.get("message_id") or ""),
                        str(item.get("reply_id") or ""),
                        str(item.get("item_id") or ""),
                        int(item.get("part_index") or 0),
                        str(item.get("app_id") or ""),
                        str(item.get("source") or "import"),
                        now,
                    ),
                )
                if cursor.rowcount > 0:
                    inserted += 1
            if summary:
                self._conn.execute(
                    "UPDATE chats SET summary=?, summary_updated_at=? "
                    "WHERE chat_key=?",
                    (summary, now, key),
                )
            self._conn.execute(
                "UPDATE chats SET updated_at=?, last_write_at=? "
                "WHERE chat_key=?",
                (now, now, key),
            )
        return {"ok": True, "chat": key, "inserted": inserted}

    # ---------- 读取 ----------

    def context(
        self,
        chat: str,
        *,
        max_messages: int = 50,
        max_chars: int = 6000,
        for_app_id: str = "",
    ) -> dict:
        key = self._key(chat)
        max_messages = max(1, min(int(max_messages), 500))
        max_chars = max(200, min(int(max_chars), 50000))
        with self._lock:
            row = self._conn.execute(
                "SELECT summary FROM chats WHERE chat_key=?", (key,)
            ).fetchone()
            summary = row["summary"] if row else ""
            rows = self._conn.execute(
                "SELECT * FROM messages WHERE chat_key=? ORDER BY id",
                (key,),
            ).fetchall()

        selected: list[sqlite3.Row] = []
        total = 0
        for item in reversed(rows):
            if len(selected) >= max_messages:
                break
            size = len(item["content"]) + len(item["sender"]) + 4
            if selected and total + size > max_chars:
                break
            selected.append(item)
            total += size
        selected.reverse()

        messages = [self._message_payload(item) for item in selected]
        ids = [self._message_key(item) for item in selected]
        return {
            "chat": key,
            "summary": summary,
            "messages": messages,
            "ids": ids,
            "for_app_id": for_app_id,
        }

    def snapshot(self, chat: str) -> dict | None:
        key = self._key(chat)
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM chats WHERE chat_key=?", (key,)
            ).fetchone()
            if row is None:
                return None
            rows = self._conn.execute(
                "SELECT * FROM messages WHERE chat_key=? ORDER BY id",
                (key,),
            ).fetchall()
        return {
            "chat": key,
            "title": row["title"],
            "chat_type": row["chat_type"],
            "summary": row["summary"],
            "summary_updated_at": row["summary_updated_at"],
            "updated_at": row["updated_at"],
            "last_write_at": row["last_write_at"],
            "messages": [self._message_payload(item) for item in rows],
        }

    def stats(self, chat: str) -> dict:
        key = self._key(chat)
        with self._lock:
            row = self._conn.execute(
                """
                SELECT c.chat_key, c.last_write_at, c.next_retry_at,
                       c.compress_fail_count, c.summary,
                       COUNT(m.id) AS msg_count,
                       COALESCE(SUM(
                           LENGTH(m.content) + LENGTH(m.sender) + 4
                       ), 0) AS chars
                FROM chats c
                LEFT JOIN messages m ON m.chat_key = c.chat_key
                WHERE c.chat_key=?
                GROUP BY c.chat_key
                """,
                (key,),
            ).fetchone()
        if row is None:
            return {
                "chat": key,
                "count": 0,
                "chars": 0,
                "summary": "",
                "last_write_at": "",
                "next_retry_at": None,
                "fail_count": 0,
            }
        return {
            "chat": key,
            "count": int(row["msg_count"]),
            "chars": int(row["chars"]),
            "summary": row["summary"],
            "last_write_at": row["last_write_at"],
            "next_retry_at": row["next_retry_at"],
            "fail_count": int(row["compress_fail_count"]),
        }

    def stats_all(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT c.chat_key, c.last_write_at, c.next_retry_at,
                       c.compress_fail_count, c.summary,
                       COUNT(m.id) AS msg_count,
                       COALESCE(SUM(
                           LENGTH(m.content) + LENGTH(m.sender) + 4
                       ), 0) AS chars
                FROM chats c
                LEFT JOIN messages m ON m.chat_key = c.chat_key
                GROUP BY c.chat_key
                """
            ).fetchall()
        return [
            {
                "chat": row["chat_key"],
                "count": int(row["msg_count"]),
                "chars": int(row["chars"]),
                "summary": row["summary"],
                "last_write_at": row["last_write_at"],
                "next_retry_at": row["next_retry_at"],
                "fail_count": int(row["compress_fail_count"]),
            }
            for row in rows
        ]

    def counts(self) -> dict:
        with self._lock:
            chats = self._conn.execute(
                "SELECT COUNT(*) FROM chats"
            ).fetchone()[0]
            messages = self._conn.execute(
                "SELECT COUNT(*) FROM messages"
            ).fetchone()[0]
        return {"chats": int(chats), "messages": int(messages)}

    # ---------- 压缩 ----------

    def compression_segment(
        self, chat: str, *, keep_recent: int, compress_batch: int
    ) -> list[dict]:
        key = self._key(chat)
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM messages WHERE chat_key=? ORDER BY id",
                (key,),
            ).fetchall()
        limit = len(rows) - max(0, int(keep_recent))
        if limit <= 0:
            return []
        count = min(max(1, int(compress_batch)), limit)
        boundary = self._assistant_boundary(rows, count, limit)
        if boundary is None:
            boundary = count
        return [self._message_payload(item) | {"id": item["id"]}
                for item in rows[:boundary]]

    def apply_summary(
        self, chat: str, up_to_id: int, summary: str
    ) -> int:
        key = self._key(chat)
        now = now_iso()
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE chats SET summary=?, summary_updated_at=?, "
                "updated_at=? WHERE chat_key=?",
                (summary, now, now, key),
            )
            cursor = self._conn.execute(
                "DELETE FROM messages WHERE chat_key=? AND id<=?",
                (key, int(up_to_id)),
            )
        return cursor.rowcount

    def drop_oldest(self, chat: str, count: int) -> int:
        key = self._key(chat)
        with self._lock, self._conn:
            rows = self._conn.execute(
                "SELECT id FROM messages WHERE chat_key=? ORDER BY id LIMIT ?",
                (key, max(0, int(count))),
            ).fetchall()
            ids = [row["id"] for row in rows]
            if not ids:
                return 0
            placeholders = ",".join("?" for _ in ids)
            self._conn.execute(
                f"DELETE FROM messages WHERE id IN ({placeholders})", ids
            )
        return len(ids)

    def mark_failure(self, chat: str, next_retry_at: str) -> None:
        key = self._key(chat)
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE chats SET compress_fail_count="
                "compress_fail_count+1, next_retry_at=? WHERE chat_key=?",
                (next_retry_at, key),
            )

    def clear_failure(self, chat: str) -> None:
        key = self._key(chat)
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE chats SET compress_fail_count=0, next_retry_at=NULL "
                "WHERE chat_key=?",
                (key,),
            )

    # ---------- 内部 ----------

    def _ensure_chat(
        self, key: str, title: str, chat_type: str | None, now: str
    ) -> None:
        self._conn.execute(
            """
            INSERT INTO chats (
                chat_key, title, chat_type, created_at, updated_at,
                last_write_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(chat_key) DO UPDATE SET
                title=CASE WHEN excluded.title <> ''
                           THEN excluded.title ELSE chats.title END,
                chat_type=COALESCE(excluded.chat_type, chats.chat_type),
                updated_at=excluded.updated_at
            """,
            (key, title or key, chat_type, now, now, now),
        )

    @staticmethod
    def _assistant_boundary(
        rows: list[sqlite3.Row], start: int, limit: int
    ) -> int | None:
        for boundary in range(start, 0, -1):
            if rows[boundary - 1]["role"] == "assistant":
                return boundary
        for boundary in range(start + 1, limit + 1):
            if rows[boundary - 1]["role"] == "assistant":
                return boundary
        return None

    @staticmethod
    def _message_key(row: sqlite3.Row) -> str:
        if row["message_id"]:
            return row["message_id"]
        if row["reply_id"]:
            return (
                f"reply:{row['reply_id']}:{row['item_id']}:"
                f"{row['part_index']}"
            )
        return f"row:{row['id']}"

    @staticmethod
    def _message_payload(row: sqlite3.Row) -> dict:
        content = row["content"]
        if len(content) > MAX_CONTEXT_MESSAGE_CHARS:
            content = content[:MAX_CONTEXT_MESSAGE_CHARS] + "…"
        return {
            "id": row["id"],
            "role": row["role"],
            "content": content,
            "sender": row["sender"],
            "ts": row["ts"],
            "message_id": row["message_id"],
            "reply_id": row["reply_id"],
            "item_id": row["item_id"],
            "part_index": row["part_index"],
            "app_id": row["app_id"],
            "source": row["source"],
        }

    @staticmethod
    def _key(chat: str) -> str:
        key = normalize_chat_key(chat)
        if not key:
            raise ValueError("chat 不能为空")
        return key
