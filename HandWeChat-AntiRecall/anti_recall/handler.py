# -*- coding: utf-8 -*-
"""防撤回应用的核心处理逻辑。"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timedelta

from handwechat_gateway_sdk import Decision, Offer, ResponseItem

from .coins import ChatCoinService
from .models import MessageRecord
from .parser import parse_recall

WINDOW_SECONDS = 130

log = logging.getLogger(__name__)


class AntiRecallApp:
    """在内存中记录每条消息，撤回时回复被撤回的内容。"""

    def __init__(self, coins: ChatCoinService | None = None,
                 group_provider: Callable[[], str] | None = None,
                 clock: Callable[[], datetime] | None = None) -> None:
        self.history: dict[str, list[MessageRecord]] = {}
        self.coins = coins
        self.group_provider = group_provider
        self._clock = clock

    def handle(self, offer: Offer) -> Decision:
        try:
            now = self._now()
            content = (offer.content or "").strip()
            if not content:
                return Decision.rewrite()

            nick = parse_recall(content)
            if nick is not None:
                return self._handle_recall(offer, nick, now)

            sender = offer.sender
            records = self.history.setdefault(sender, [])
            self._prune(records, now)
            records.append(
                MessageRecord(
                    content=content,
                    received_at=now,
                    msg_id=str(offer.message_id),
                )
            )
            self._submit_award(sender, content, now)
            return Decision.rewrite()

        except Exception:
            log.exception("handle failed")
            return Decision.rewrite()

    def _handle_recall(self, offer: Offer, nick: str, now: datetime) -> Decision:
        key = self._find_user_key(nick)
        if key is None:
            log.warning("recall: no history for nick=%r", nick)
            return Decision.rewrite()

        records = self.history[key]
        self._prune(records, now)
        if not records:
            log.warning("recall: empty history nick=%r key=%r", nick, key)
            return Decision.rewrite()

        rec = records.pop()
        log.info("recall: nick=%r key=%r -> %r", nick, key, rec.content)
        self._submit_penalty(key, now)
        return Decision.consume(
            response=[
                *[ResponseItem.keep(item.id) for item in offer.response],
                ResponseItem.new(text=f"{nick} 撤回了消息：{rec.content}"),
            ]
        )

    def _now(self) -> datetime:
        return self._clock() if self._clock else datetime.now()

    def _submit_award(self, sender: str, content: str,
                      now: datetime) -> None:
        if self.coins is None:
            return
        self.coins.submit_award(self._group_title(), sender, content, now)

    def _submit_penalty(self, sender: str, now: datetime) -> None:
        if self.coins is None:
            return
        self.coins.submit_penalty(self._group_title(), sender, now)

    def _group_title(self) -> str:
        if self.group_provider is None:
            return ""
        try:
            return self.group_provider() or ""
        except Exception:
            log.exception("group provider failed")
            return ""

    def _prune(self, records: list[MessageRecord], now: datetime) -> None:
        cutoff = now - timedelta(seconds=WINDOW_SECONDS)
        while records and records[0].received_at < cutoff:
            records.pop(0)

    def _find_user_key(self, nick: str) -> str | None:
        if nick in self.history:
            return nick
        for key in self.history:
            if not key:
                continue
            if key in nick or nick in key:
                return key
        return None
