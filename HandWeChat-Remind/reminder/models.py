# -*- coding: utf-8 -*-
"""提醒数据模型。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

_GROUP_COUNT = re.compile(r"\s*[（(]\s*\d+\s*[）)]\s*$")


def strip_group_count(title: str) -> str:
    """去掉会话名末尾的群人数括号，如「888种田大队（71）」→「888种田大队」。"""

    stripped = _GROUP_COUNT.sub("", title).strip()
    return stripped or title


@dataclass
class Reminder:
    id: str
    trigger_time: str
    is_cron: bool
    sender: str
    message: str
    dispatch_id: str
    created_at: str
    trigger_dt: str | None
    last_fired: str | None
    chat_title: str = ""
    chat_type: str | None = None

    def created_dt(self) -> datetime:
        return datetime.fromisoformat(self.created_at)

    def trigger_datetime(self) -> datetime | None:
        if not self.trigger_dt:
            return None
        return datetime.fromisoformat(self.trigger_dt)

    def last_fired_dt(self) -> datetime | None:
        if not self.last_fired:
            return None
        return datetime.fromisoformat(self.last_fired)

    def matches_chat(self, chat_title: str, chat_type: str | None) -> bool:
        """仅当提醒绑定的会话就是当前会话时才允许触发。

        未绑定会话的旧数据永不触发；chat_type 只在一头一尾都有值时才比较。
        """

        if not self.chat_title or self.chat_title != chat_title:
            return False
        if self.chat_type and chat_type and self.chat_type != chat_type:
            return False
        return True

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "trigger_time": self.trigger_time,
            "is_cron": self.is_cron,
            "sender": self.sender,
            "message": self.message,
            "dispatch_id": self.dispatch_id,
            "created_at": self.created_at,
            "trigger_dt": self.trigger_dt,
            "last_fired": self.last_fired,
            "chat_title": self.chat_title,
            "chat_type": self.chat_type,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Reminder":
        return cls(
            id=str(data["id"]),
            trigger_time=str(data["trigger_time"]),
            is_cron=bool(data["is_cron"]),
            sender=str(data["sender"]),
            message=str(data.get("message") or ""),
            dispatch_id=str(data.get("dispatch_id") or ""),
            created_at=str(data["created_at"]),
            trigger_dt=data.get("trigger_dt"),
            last_fired=data.get("last_fired"),
            chat_title=strip_group_count(str(data.get("chat_title") or "")),
            chat_type=data.get("chat_type") or None,
        )
