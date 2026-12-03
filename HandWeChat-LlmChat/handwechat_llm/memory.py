# -*- coding: utf-8 -*-
"""按聊天维护的对话记忆：上限、压缩、落盘。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import hashlib
import json
import logging
import os
from pathlib import Path
import re

from .chat_title import normalize_chat_title
from .config import MemoryConfig

_ROLE_USER = "user"
_ROLE_ASSISTANT = "assistant"
_INVALID_FILENAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


@dataclass
class Message:
    role: str
    content: str
    sender: str = ""
    ts: str = ""
    dispatch_id: str = ""
    app_id: str = ""
    reply_id: str = ""

    def to_dict(self) -> dict:
        return {
            "role": self.role,
            "content": self.content,
            "sender": self.sender,
            "ts": self.ts,
            "dispatch_id": self.dispatch_id,
            "app_id": self.app_id,
            "reply_id": self.reply_id,
        }

    @classmethod
    def from_dict(cls, data) -> "Message | None":
        if not isinstance(data, dict):
            return None
        role = data.get("role")
        content = data.get("content")
        if role not in (_ROLE_USER, _ROLE_ASSISTANT) or not isinstance(content, str):
            return None
        sender = data.get("sender")
        ts = data.get("ts")
        dispatch_id = data.get("dispatch_id")
        app_id = data.get("app_id")
        reply_id = data.get("reply_id")
        return cls(
            role=role,
            content=content,
            sender=sender if isinstance(sender, str) else "",
            ts=ts if isinstance(ts, str) else "",
            dispatch_id=dispatch_id if isinstance(dispatch_id, str) else "",
            app_id=app_id if isinstance(app_id, str) else "",
            reply_id=reply_id if isinstance(reply_id, str) else "",
        )

    def render(self) -> str:
        if self.role == _ROLE_USER and self.sender:
            return f"{self.sender}：{self.content}"
        if self.role == _ROLE_ASSISTANT and self.app_id:
            return f"[机器人:{self.app_id}] {self.content}"
        return self.content


@dataclass
class ChatMemory:
    chat: str
    summary: str = ""
    messages: list[Message] = field(default_factory=list)

    def add_user(
        self,
        content: str,
        sender: str = "",
        ts: str | None = None,
        dispatch_id: str = "",
    ) -> None:
        self.messages.append(
            Message(
                role=_ROLE_USER,
                content=content,
                sender=sender or "",
                ts=ts or _now_iso(),
                dispatch_id=dispatch_id or "",
            )
        )

    def add_assistant(self, content: str, ts: str | None = None) -> None:
        self.messages.append(
            Message(role=_ROLE_ASSISTANT, content=content, ts=ts or _now_iso())
        )

    def add_bot_reply(
        self,
        content: str,
        app_id: str,
        ts: str | None = None,
        reply_id: str = "",
    ) -> None:
        self.messages.append(
            Message(
                role=_ROLE_ASSISTANT,
                content=content,
                ts=ts or _now_iso(),
                app_id=app_id or "",
                reply_id=reply_id or "",
            )
        )

    def find_reply(self, reply_id: str) -> Message | None:
        if not reply_id:
            return None
        for message in reversed(self.messages):
            if message.reply_id == reply_id:
                return message
        return None

    def find_dispatch(self, dispatch_id: str) -> Message | None:
        if not dispatch_id:
            return None
        for message in reversed(self.messages):
            if message.dispatch_id == dispatch_id:
                return message
        return None

    def needs_compression(self, max_messages: int) -> bool:
        return len(self.messages) > max_messages

    def compression_segment(
        self, keep_recent: int, compress_batch: int
    ) -> list[Message] | None:
        """选出可以压缩的最旧一段。

        优先以机器人回复结尾，避免把一轮问答切开；群聊里可能长时间只有
        用户消息，这种情况下允许在用户消息边界切分，保证压缩不会卡住。
        """

        limit = len(self.messages) - keep_recent
        if limit <= 0:
            return None
        count = min(compress_batch, limit)
        boundary = self._assistant_boundary(count, limit)
        if boundary is None:
            boundary = count
        return self.messages[:boundary]

    def _assistant_boundary(self, start: int, limit: int) -> int | None:
        for boundary in range(start, 0, -1):
            if self.messages[boundary - 1].role == _ROLE_ASSISTANT:
                return boundary
        for boundary in range(start + 1, limit + 1):
            if self.messages[boundary - 1].role == _ROLE_ASSISTANT:
                return boundary
        return None

    def apply_summary(self, count: int, summary: str) -> None:
        self.summary = summary
        del self.messages[:count]

    def drop_oldest(self, count: int) -> None:
        del self.messages[:count]

    def render(self) -> list[dict]:
        """连续的多人发言合并成一段 user 消息。"""

        rendered: list[dict] = []
        for message in self.messages:
            text = message.render()
            if (
                message.role == _ROLE_USER
                and rendered
                and rendered[-1]["role"] == _ROLE_USER
            ):
                rendered[-1]["content"] += "\n" + text
            else:
                rendered.append({"role": message.role, "content": text})
        return rendered

    def to_dict(self) -> dict:
        return {
            "chat": self.chat,
            "summary": self.summary,
            "messages": [message.to_dict() for message in self.messages],
            "updated_at": _now_iso(),
        }

    @classmethod
    def from_dict(cls, data, chat: str) -> "ChatMemory":
        if not isinstance(data, dict):
            return cls(chat=chat)
        summary = data.get("summary")
        messages: list[Message] = []
        raw_messages = data.get("messages")
        if isinstance(raw_messages, list):
            for item in raw_messages:
                message = Message.from_dict(item)
                if message is not None:
                    messages.append(message)
        return cls(
            chat=chat,
            summary=summary if isinstance(summary, str) else "",
            messages=messages,
        )


class MemoryStore:
    """按聊天懒加载与保存记忆文件。"""

    def __init__(self, config: MemoryConfig, logger: logging.Logger | None = None):
        self.config = config
        self.logger = logger or logging.getLogger(__name__)
        self._cache: dict[str, ChatMemory] = {}

    def get(self, chat: str) -> ChatMemory:
        memory = self._cache.get(chat)
        if memory is not None:
            return memory
        memory = self._load(chat)
        self._cache[chat] = memory
        return memory

    def save(self, memory: ChatMemory) -> bool:
        if not self.config.persist:
            return True
        path = self._path(memory.chat)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            payload = json.dumps(memory.to_dict(), ensure_ascii=False, indent=2)
            temp = path.with_name(f".{path.name}.tmp")
            temp.write_text(payload, encoding="utf-8")
            os.replace(temp, path)
        except OSError as exc:
            self.logger.warning("记忆落盘失败 chat=%s：%s", memory.chat, exc)
            return False
        return True

    def migrate_titles(self) -> None:
        """把旧文件里的「群名（2）」迁移到归一化后的会话名。"""

        if not self.config.persist or not self.config.dir.exists():
            return
        for path in sorted(self.config.dir.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                self.logger.warning("迁移记忆时读取失败 %s：%s", path, exc)
                continue
            if not isinstance(data, dict):
                continue
            chat = data.get("chat")
            if not isinstance(chat, str) or not chat:
                continue
            normalized = normalize_chat_title(chat)
            if normalized == chat:
                continue
            target = self._path(normalized)
            if target.exists():
                self.logger.warning(
                    "记忆迁移跳过：%s 已存在，保留旧文件 %s",
                    target.name,
                    path.name,
                )
                continue

            memory = ChatMemory.from_dict(data, normalized)
            if not self.save(memory):
                continue
            backup = path.with_name(f"{path.name}.migrated")
            try:
                os.replace(path, backup)
            except OSError as exc:
                self.logger.warning("旧记忆文件改名失败 %s：%s", path, exc)
                continue
            self._cache.pop(chat, None)
            self._cache[normalized] = memory
            self.logger.info("记忆迁移完成 %s -> %s", chat, normalized)

    def _load(self, chat: str) -> ChatMemory:
        if not self.config.persist:
            return ChatMemory(chat=chat)
        path = self._path(chat)
        if not path.exists():
            return ChatMemory(chat=chat)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            self.logger.warning("读取记忆失败 chat=%s：%s", chat, exc)
            return ChatMemory(chat=chat)
        return ChatMemory.from_dict(data, chat)

    def _path(self, chat: str) -> Path:
        slug = _INVALID_FILENAME.sub("_", chat).strip(" .")
        slug = re.sub(r"\s+", "_", slug)[:60] or "chat"
        digest = hashlib.sha1(chat.encode("utf-8")).hexdigest()[:8]
        return self.config.dir / f"{slug}-{digest}.json"
