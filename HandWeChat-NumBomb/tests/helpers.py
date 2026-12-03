# -*- coding: utf-8 -*-
"""测试公共工具：假 hooks、假 offer 构造。"""

from __future__ import annotations

import asyncio

from handwechat_gateway_sdk import Offer

from numbomb.config import GameConfig
from numbomb.engine import EngineHooks, GameEngine


def make_config(**overrides) -> GameConfig:
    config = GameConfig()
    for key, value in overrides.items():
        setattr(config, key, value)
    return config


class FakeHooks:
    def __init__(self, pin_ok: bool = True, bomb: int = 66, penalty: str = "做3个深蹲"):
        self.pin_ok = pin_ok
        self.bomb = bomb
        self.penalty = penalty
        self.sent = []          # [(group_id, text)]
        self.pinned = []        # [group_id]
        self.unpinned = []      # [group_id]
        self.now_value = 1000.0

    async def send_text(self, group_id: str, text: str,
                        dispatch_id: str = "") -> None:
        self.sent.append((group_id, text))

    async def pin_app(self, group_id: str) -> bool:
        if not self.pin_ok:
            return False
        self.pinned.append(group_id)
        return True

    async def unpin_app(self, group_id: str) -> None:
        self.unpinned.append(group_id)

    def randint(self, low: int, high: int) -> int:
        assert low <= self.bomb <= high, f"炸弹 {self.bomb} 超出范围 {low}~{high}"
        return self.bomb

    def choice(self, options) -> str:
        return self.penalty

    def now(self) -> float:
        self.now_value += 1.0
        return self.now_value

    def texts(self) -> list:
        return [text for _, text in self.sent]


def make_engine(config: GameConfig, hooks: FakeHooks) -> GameEngine:
    return GameEngine(
        config,
        EngineHooks(
            send_text=hooks.send_text,
            pin_app=hooks.pin_app,
            unpin_app=hooks.unpin_app,
            randint=hooks.randint,
            choice=hooks.choice,
            now=hooks.now,
        ),
    )


def make_offer(content: str, sender: str = "张三", msg_id: str = "128") -> Offer:
    return Offer(
        offer_id="o-1",
        dispatch_id="d-1",
        pinned=False,
        deadline_ms=800,
        pin=None,
        content=content,
        sender=sender,
        message={"id": msg_id, "content": content, "sender": sender},
    )


async def signup_and_play(
    engine: GameEngine,
    hooks: FakeHooks,
    group: str = "群A",
    players=("张三", "李四", "王五"),
) -> None:
    """启动一局并进入 PLAYING，炸弹由 hooks.bomb 指定。"""
    await engine.dispatch(group, "启动数字炸弹", players[0])
    for name in players:
        await engine.dispatch(group, "报名", name)
    await engine.dispatch(group, "开始", players[0])


def run(coro):
    return asyncio.run(coro)
