# -*- coding: utf-8 -*-
"""调度器：每秒扫描到期提醒，按触发时刻合并后提交发送。"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Protocol

from .models import Reminder
from .store import ReminderStore
from .time_parser import advance_cron, make_cron

log = logging.getLogger("reminder.scheduler")

TICK_SECONDS = 1.0
DEFAULT_MERGE_MAX_CHARS = 500
SEPARATOR = "\n"

ChatProvider = Callable[[], tuple[str, str | None]]


class SendClient(Protocol):
    connected: bool

    async def send(
        self, text: str, request_id: str = "", dispatch_id: str = ""
    ) -> None: ...


def with_mention(sender: str, text: str) -> str:
    return f"[@{sender}] {text}" if sender else text


def entry_text(reminder: Reminder) -> str:
    body = reminder.message or "你设定的时间到了。"
    return with_mention(reminder.sender, body)


def build_text(reminders: list[Reminder], max_chars: int) -> tuple[str, list[str]]:
    """把同一时刻的提醒拼成一条消息；超长时按条目截断并加省略号。

    返回 (消息文本, 被截掉的 reminder id 列表)。
    """

    kept: list[str] = []
    total = 0
    dropped: list[str] = []
    for index, reminder in enumerate(reminders):
        part = entry_text(reminder)
        extra = len(part) + (len(SEPARATOR) if kept else 0)
        if total + extra > max_chars:
            dropped = [r.id for r in reminders[index:]]
            break
        kept.append(part)
        total += extra

    if not kept and reminders:
        first = entry_text(reminders[0])
        return first[: max(0, max_chars - 1)] + "…", [r.id for r in reminders[1:]]

    text = SEPARATOR.join(kept)
    if dropped:
        if len(text) + 1 <= max_chars:
            text += "…"
        else:
            text = text[: max(0, max_chars - 1)] + "…"
    return text, dropped


class Scheduler:
    def __init__(
        self,
        store: ReminderStore,
        client: SendClient,
        *,
        merge_max_chars: int = DEFAULT_MERGE_MAX_CHARS,
        chat_provider: ChatProvider | None = None,
    ) -> None:
        self.store = store
        self.client = client
        self.merge_max_chars = max(1, int(merge_max_chars))
        self.chat_provider: ChatProvider = chat_provider or (lambda: ("", None))

    async def run(self) -> None:
        while True:
            try:
                await self._tick()
            except Exception:
                log.exception("调度 tick 失败")
            await asyncio.sleep(TICK_SECONDS)

    async def _tick(self) -> None:
        now = datetime.now()
        chat_title, chat_type = self.chat_provider()
        due: dict[datetime, list[tuple[Reminder, bool]]] = {}
        for reminder in self.store.snapshot():
            if not reminder.matches_chat(chat_title, chat_type):
                log.debug(
                    "会话不匹配，提醒顺延 reminder_id=%s chat=%s current=%s",
                    reminder.id,
                    reminder.chat_title,
                    chat_title,
                )
                continue
            try:
                if reminder.is_cron:
                    base = reminder.last_fired_dt() or reminder.created_dt()
                    next_dt = make_cron(reminder.trigger_time, base).get_next(datetime)
                    if now >= next_dt:
                        due.setdefault(next_dt, []).append((reminder, False))
                else:
                    trigger_dt = reminder.trigger_datetime()
                    if trigger_dt is not None and now >= trigger_dt:
                        due.setdefault(trigger_dt, []).append((reminder, True))
            except Exception:
                log.exception("检查提醒失败 reminder_id=%s", reminder.id)

        for sched_dt, items in due.items():
            if not self.client.connected:
                log.debug("网关未连接，提醒留待下一轮 sched_dt=%s", sched_dt.isoformat())
                continue
            reminders = [reminder for reminder, _ in items]
            text, dropped = build_text(reminders, self.merge_max_chars)
            if dropped:
                log.warning(
                    "合并消息超长被截断 sched_dt=%s max_chars=%s dropped=%s",
                    sched_dt.isoformat(),
                    self.merge_max_chars,
                    ",".join(dropped),
                )
            request_id = str(uuid.uuid4())
            try:
                await self.client.send(text, request_id=request_id)
            except Exception as exc:
                log.warning(
                    "发送提醒失败，下一轮重试 sched_dt=%s request_id=%s count=%s error=%s",
                    sched_dt.isoformat(),
                    request_id,
                    len(reminders),
                    exc,
                )
                continue
            log.info(
                "发送提交 sched_dt=%s request_id=%s count=%s text=%s",
                sched_dt.isoformat(),
                request_id,
                len(reminders),
                text,
            )
            for reminder, is_once in items:
                try:
                    if is_once:
                        self.store.remove(reminder.id)
                    else:
                        last = advance_cron(reminder.trigger_time, sched_dt, now)
                        reminder.last_fired = last.isoformat(timespec="seconds")
                        self.store.update(reminder)
                        log.debug(
                            "cron 推进 expr=%s from=%s to=%s",
                            reminder.trigger_time,
                            sched_dt.isoformat(),
                            reminder.last_fired,
                        )
                except Exception:
                    log.exception("更新提醒状态失败 reminder_id=%s", reminder.id)
