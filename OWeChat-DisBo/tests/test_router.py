# -*- coding: utf-8 -*-
"""路由与规则测试：去重、decision 字段、hello.rules。"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import FakeWallet, LOGGER, make_engine, make_offer, run

from disbo.app import default_rules
from disbo.router import OfferRouter


def test_router_dedup_and_start_decision():
    async def scenario():
        engine, env, _ = make_engine(wallet=FakeWallet())
        router = OfferRouter(engine, engine.config, LOGGER)
        offer = make_offer("猜大小", "张三", "128")

        first = await router.handle_offer(offer, "群A")
        assert first.action == "consume"
        assert first.pin is True
        assert first.hold_seconds == 90
        assert first.state == "betting"

        second = await router.handle_offer(offer, "群A")
        assert second.action == "rewrite"
        starts = [t for t in env.texts() if "骰子猜大小开始" in t]
        assert len(starts) == 1
        await engine.close()

    run(scenario())


def test_router_dedups_by_dispatch_id_not_message_id():
    async def scenario():
        engine, env, _ = make_engine()
        router = OfferRouter(engine, engine.config, LOGGER)

        first = await router.handle_offer(
            make_offer("猜大小", "张三", "3", dispatch_id="d-a"), "群A"
        )
        assert first.action == "consume"
        # 上游游标回绕导致 message_id 重复，但这是网关的新一次投递，不能丢
        second = await router.handle_offer(
            make_offer("猜大小", "张三", "3", dispatch_id="d-b"), "群A"
        )
        assert second.action == "consume"
        assert any("正在进行中" in text for text in env.texts())
        await engine.close()

    run(scenario())


def test_router_uses_dispatch_id_for_wallet_key():
    async def scenario():
        wallet = FakeWallet()
        engine, env, _ = make_engine(wallet=wallet)
        router = OfferRouter(engine, engine.config, LOGGER)

        await router.handle_offer(
            make_offer("猜大小", "张三", "3", dispatch_id="d-a"), "群A"
        )
        await router.handle_offer(
            make_offer("大100", "张三", "4", dispatch_id="d-b"), "群A"
        )
        await engine.wait_idle()
        assert wallet.debits == [("张三", 100, "disbo:bet:d-b")]
        await engine.close()

    run(scenario())


def test_router_end_decision_unpins():
    async def scenario():
        engine, _, _ = make_engine(wallet=FakeWallet())
        router = OfferRouter(engine, engine.config, LOGGER)
        await router.handle_offer(make_offer("猜大小", "张三", "128"), "群A")
        decision = await router.handle_offer(
            make_offer("结束骰子", "张三", "129", dispatch_id="d-2"), "群A"
        )
        assert decision.action == "consume"
        assert decision.pin is False
        assert decision.hold_seconds is None
        assert decision.state == "idle"

    run(scenario())


def test_router_rewrites_unrelated():
    async def scenario():
        engine, env, _ = make_engine()
        router = OfferRouter(engine, engine.config, LOGGER)
        decision = await router.handle_offer(
            make_offer("今天吃什么", "张三", "128"), "群A"
        )
        assert decision.action == "rewrite"
        assert env.sent == []

    run(scenario())


def test_default_rules_match_commands():
    patterns = [re.compile(item["regex"]) for item in default_rules()]

    def matches(text: str) -> bool:
        return any(pattern.search(text) for pattern in patterns)

    for text in (
        "猜大小", "结束骰子", "帮助",
        "大 100", "小200", "押大 50", " 大　１００ ",
    ):
        assert matches(text), text
    for text in (
        "签到", "大", "大 abc", "今天吃什么",
        "金币榜", "我的金币", "金币", "余额",
    ):
        assert not matches(text), text
