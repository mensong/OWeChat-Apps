# -*- coding: utf-8 -*-
"""offer 决策适配层：消息去重 + 决策帧构造。"""

from __future__ import annotations

import logging
import time
from collections import OrderedDict
from typing import Callable

from handwechat_gateway_sdk import Decision, Offer

from .config import GameConfig
from .engine import GameEngine, Outcome


class OfferRouter:
    """把网关 offer 转成 decision，并保证同一 msgId 只处理一次。"""

    def __init__(
        self,
        engine: GameEngine,
        config: GameConfig,
        logger: logging.Logger,
    ) -> None:
        self.engine = engine
        self.config = config
        self.logger = logger
        self._seen: OrderedDict = OrderedDict()

    def _is_duplicate(self, msg_id: str) -> bool:
        if msg_id in self._seen:
            return True
        self._seen[msg_id] = time.time()
        while len(self._seen) > self.config.seen_message_limit:
            self._seen.popitem(last=False)
        return False

    def prune(self, max_age_seconds: float = 3600.0) -> None:
        """清理过期的去重缓存。"""
        now = time.time()
        stale = [
            key
            for key, ts in self._seen.items()
            if now - ts > max_age_seconds
        ]
        for key in stale:
            self._seen.pop(key, None)

    async def handle_offer(self, offer: Offer, group_id: str) -> Decision:
        msg_id = offer.message_id or offer.dispatch_id
        if not msg_id:
            self.logger.warning("offer 缺少 msgId，按无改动 rewrite 放行")
            return Decision.rewrite()
        if self._is_duplicate(msg_id):
            self.logger.info("重复消息只处理一次 msgId=%s", msg_id)
            return Decision.rewrite()

        try:
            outcome = await self.engine.dispatch(
                group_id, offer.content, offer.sender, offer.dispatch_id
            )
        except Exception:
            self.logger.exception("处理消息失败 msgId=%s，按无改动 rewrite 放行", msg_id)
            return Decision.rewrite()

        if not outcome.consume:
            return Decision.rewrite()
        return self._decision(outcome)

    def _decision(self, outcome: Outcome) -> Decision:
        hold = None
        if outcome.pin:
            hold = self.config.pin_hold_seconds
        return Decision.consume(
            pin=outcome.pin,
            hold_seconds=hold,
            state=outcome.state,
        )
