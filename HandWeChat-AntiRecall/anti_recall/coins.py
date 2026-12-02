# -*- coding: utf-8 -*-
"""聊天金币：按条奖励、每日上限与撤回惩罚。"""

from __future__ import annotations

import logging
import queue
import re
import threading
import unicodedata
from datetime import datetime

from .wallet import DailyAwardStore, DatabaseWallet, WalletError

CHAT_REASON = "chat"
RECALL_REASON = "recall_penalty"
DEDUP_SECONDS = 5
IGNORED_SENDERS = frozenset({"", "我", "对方", "未知"})
QUEUE_SIZE = 200

log = logging.getLogger(__name__)


def normalize_title(title: str | None) -> str:
    """与游戏侧一致的群标题规范化：NFKC、去空白、去掉尾部成员数。"""
    if not title:
        return ""
    text = unicodedata.normalize("NFKC", title)
    text = re.sub(r"\s+", "", text)
    text = re.sub(r"[\(（]\d+人?[\)）]$", "", text)
    return text


class ChatCoinService:
    """金币操作在线程队列里执行，不阻塞网关 offer 的处理链路。"""

    def __init__(self, wallet: DatabaseWallet, daily_store: DailyAwardStore,
                 per_message: int, daily_cap: int, recall_penalty: int,
                 background: bool = True, clock=None):
        self.wallet = wallet
        self.daily = daily_store
        self.per_message = max(0, int(per_message))
        self.daily_cap = max(0, int(daily_cap))
        self.recall_penalty = max(0, int(recall_penalty))
        self._clock = clock
        self._content_seen: dict[tuple[str, str, str], float] = {}
        self._queue: queue.Queue | None = None
        if background:
            self._queue = queue.Queue(maxsize=QUEUE_SIZE)
            threading.Thread(target=self._run, name="chat-coins",
                             daemon=True).start()

    def _now(self) -> datetime:
        return self._clock() if self._clock else datetime.now()

    def submit_award(self, group_title: str, sender: str, content: str,
                     now: datetime | None = None) -> None:
        if self.per_message <= 0:
            return
        self._submit(self._award, group_title, sender, content,
                     now or self._now())

    def submit_penalty(self, group_title: str, sender: str,
                       now: datetime | None = None) -> None:
        if self.recall_penalty <= 0:
            return
        self._submit(self._penalize, group_title, sender, now or self._now())

    def _submit(self, fn, *args) -> None:
        if self._queue is None:
            self._call(fn, *args)
            return
        try:
            self._queue.put_nowait((fn, args))
        except queue.Full:
            log.warning("chat coins queue full; drop %s", fn.__name__)

    def _run(self) -> None:
        while True:
            fn, args = self._queue.get()
            self._call(fn, *args)

    @staticmethod
    def _call(fn, *args) -> None:
        try:
            fn(*args)
        except Exception:
            log.exception("chat coins task failed: %s", fn.__name__)

    def _award(self, group_title: str, sender: str, content: str,
               now: datetime) -> None:
        group = normalize_title(group_title)
        if not group or sender in IGNORED_SENDERS:
            return
        if self._is_dupe(group, sender, content, now):
            return
        today = now.date().isoformat()
        ts = now.isoformat(timespec="seconds")
        try:
            self.wallet.ensure_player(group, sender, ts)
            used = self.daily.get(group, today, sender)
            award = (min(self.per_message, self.daily_cap - used)
                     if self.daily_cap > 0 else self.per_message)
            if award <= 0:
                return
            self.wallet.adjust_coins(group, sender, award, CHAT_REASON, ts)
            self.daily.add(group, today, sender, award)
        except WalletError as exc:
            log.warning("chat coins award failed: group=%r sender=%r err=%s",
                        group, sender, exc)

    def _penalize(self, group_title: str, sender: str,
                  now: datetime) -> None:
        group = normalize_title(group_title)
        if not group or sender in IGNORED_SENDERS:
            return
        ts = now.isoformat(timespec="seconds")
        try:
            player = self.wallet.get_player(group, sender)
            if player is None:
                return
            coins = max(0, int(player.get("coins") or 0))
            deduct = min(self.recall_penalty, coins)
            if deduct <= 0:
                return
            self.wallet.adjust_coins(group, sender, -deduct, RECALL_REASON, ts)
        except WalletError as exc:
            log.warning("recall penalty failed: group=%r sender=%r err=%s",
                        group, sender, exc)

    def _is_dupe(self, group: str, sender: str, content: str,
                 now: datetime) -> bool:
        key = (group, sender, content)
        current = now.timestamp()
        last = self._content_seen.get(key)
        if last is not None and current - last < DEDUP_SECONDS:
            return True
        if len(self._content_seen) > 5000:
            cutoff = current - DEDUP_SECONDS
            self._content_seen = {k: v for k, v in self._content_seen.items()
                                  if v >= cutoff}
        self._content_seen[key] = current
        return False
