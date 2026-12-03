# -*- coding: utf-8 -*-
"""测试公共工具：假钱包、假 hooks、假 offer 构造。"""

from __future__ import annotations

import asyncio
import logging

from handwechat_gateway_sdk import Offer

from disbo.config import GameConfig
from disbo.database import InsufficientCoins
from disbo.engine import DiceEngine, EngineHooks

LOGGER = logging.getLogger("disbo.test")


def make_config(**overrides) -> GameConfig:
    config = GameConfig()
    # 单测默认关闭“最后 N 秒重置倒计时”，需要时显式打开。
    config.late_bet_grace_seconds = 0.0
    for key, value in overrides.items():
        setattr(config, key, value)
    return config


class FakeWallet:
    def __init__(self, balances=None):
        self.balances = dict(balances or {})
        self.debits = []
        self.credits = []
        self.fail_with = None

    def _maybe_fail(self):
        if self.fail_with is not None:
            raise self.fail_with

    async def balance(self, group: str, player: str) -> int:
        self._maybe_fail()
        return self.balances.setdefault(player, 1000)

    async def debit(self, group: str, player: str, amount: int,
                    idempotency_key: str) -> int:
        self._maybe_fail()
        current = self.balances.setdefault(player, 1000)
        if current < amount:
            raise InsufficientCoins(f"insufficient coins for {player}", 400)
        self.balances[player] = current - amount
        self.debits.append((player, amount, idempotency_key))
        return self.balances[player]

    async def credit(self, group: str, player: str, amount: int, reason: str,
                     idempotency_key: str) -> int:
        self._maybe_fail()
        current = self.balances.setdefault(player, 1000)
        self.balances[player] = current + amount
        self.credits.append((player, amount, reason, idempotency_key))
        return self.balances[player]


class Env:
    def __init__(self, die: int = 5):
        self.die = die
        self.sent = []
        self.unpins = 0
        self.now_value = 1000.0

    async def send_text(self, group: str, text: str,
                        dispatch_id: str = "") -> None:
        self.sent.append((group, text))

    async def request_unpin(self) -> None:
        self.unpins += 1

    def randint(self, low: int, high: int) -> int:
        assert low <= self.die <= high
        return self.die

    def now(self) -> float:
        return self.now_value

    def texts(self) -> list:
        return [text for _, text in self.sent]


def make_engine(config=None, env=None, wallet=None):
    config = config or make_config()
    env = env or Env()
    wallet = wallet or FakeWallet()
    hooks = EngineHooks(
        send_text=env.send_text,
        wallet=wallet,
        unpin_app=env.request_unpin,
        randint=env.randint,
        now=env.now,
        logger=LOGGER,
    )
    return DiceEngine(config, hooks), env, wallet


def make_offer(content: str, sender: str = "张三", message_id: str = "128",
               pinned: bool = False, dispatch_id: str = "d-1") -> Offer:
    return Offer(
        offer_id="o-1",
        dispatch_id=dispatch_id,
        pinned=pinned,
        deadline_ms=1000,
        pin=None,
        content=content,
        sender=sender,
        message={"id": message_id, "content": content, "sender": sender},
    )


def run(coro):
    return asyncio.run(coro)
