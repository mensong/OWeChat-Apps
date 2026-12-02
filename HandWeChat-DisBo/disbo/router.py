# -*- coding: utf-8 -*-
"""offer 决策适配层：消息去重 + 决策帧构造。"""

from __future__ import annotations

import logging
import time
from collections import OrderedDict

from handwechat_gateway_sdk import Decision, Offer

from .config import GameConfig
from .engine import DiceEngine, Outcome


class OfferRouter:
    """把网关 offer 转成 decision，并保证同一条消息只处理一次。"""

    def __init__(
        self,
        engine: DiceEngine,
        config: GameConfig,
        logger: logging.Logger,
    ) -> None:
        self.engine = engine
        self.config = config
        self.logger = logger
        self._seen: OrderedDict = OrderedDict()

    def _is_duplicate(self, message_id: str) -> bool:
        if message_id in self._seen:
            return True
        self._seen[message_id] = time.time()
        while len(self._seen) > self.config.seen_message_limit:
            self._seen.popitem(last=False)
        return False

    async def handle_offer(
        self, offer: Offer, group: str, recover: bool = False
    ) -> Decision:
        # 上游 message.id 是上游进程内的自增游标，进程重启后会回绕，
        # 不能当唯一标识；去重与钱包幂等键都用网关每次投递生成的 dispatch_id。
        dispatch_id = offer.dispatch_id or offer.message_id
        if not dispatch_id:
            self.logger.warning("offer 缺少消息标识，按无改动 rewrite 放行")
            return Decision.rewrite()
        if self._is_duplicate(dispatch_id):
            self.logger.info(
                "重复消息只处理一次 dispatch_id=%s message_id=%s",
                dispatch_id, offer.message_id,
            )
            return Decision.rewrite()

        try:
            outcome = await self.engine.dispatch(
                offer.content,
                offer.sender,
                group,
                pinned=offer.pinned,
                dispatch_id=dispatch_id,
                recover=recover,
            )
        except Exception:
            self.logger.exception(
                "处理消息失败 dispatch_id=%s，按无改动 rewrite 放行",
                dispatch_id,
            )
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
