# -*- coding: utf-8 -*-
"""骰子状态机测试：下注、改注、结算、结束与恢复。"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import Env, FakeWallet, make_config, make_engine, run

from disbo.engine import parse_bet, normalize_group


def test_parse_bet_variants():
    assert parse_bet("大 100") == ("大", 100)
    assert parse_bet("小200") == ("小", 200)
    assert parse_bet("押大 50") == ("大", 50)
    assert parse_bet("押 小 30") == ("小", 30)
    assert parse_bet("大　１００") == ("大", 100)
    assert parse_bet("  大100  ") == ("大", 100)
    assert parse_bet("大") is None
    assert parse_bet("大 abc") is None
    assert parse_bet("大 12 3") is None
    assert parse_bet("") is None


def test_normalize_group():
    assert normalize_group("888 种田大队(32)") == "888种田大队"
    assert normalize_group("888 种田大队（33）") == "888种田大队"
    assert normalize_group("888种田大队") == "888种田大队"
    assert normalize_group("群A(5人)") == "群A"


def test_start_and_bet():
    async def scenario():
        wallet = FakeWallet({"张三": 500})
        engine, env, _ = make_engine(wallet=wallet)
        out = await engine.dispatch("猜大小", "张三", "群A")
        assert out.consume and out.pin is True
        assert out.state == "betting"
        assert "骰子猜大小开始" in env.texts()[-1]
        assert "单注 1~500 金币" in env.texts()[-1]

        out = await engine.dispatch(
            "大 100", "张三", "群A", pinned=True, dispatch_id="m1"
        )
        assert out.consume and out.pin is True
        await engine.wait_idle()
        assert wallet.balances["张三"] == 400
        assert wallet.debits == [("张三", 100, "disbo:bet:m1")]
        assert "下注【大】100" in env.texts()[-1]
        await engine.close()

    run(scenario())


def test_change_bet_and_same_bet():
    async def scenario():
        wallet = FakeWallet({"张三": 500})
        engine, env, _ = make_engine(wallet=wallet)
        await engine.dispatch("猜大小", "张三", "群A")
        await engine.dispatch("大 100", "张三", "群A",
                              pinned=True, dispatch_id="m1")
        await engine.wait_idle()
        await engine.dispatch("大 300", "张三", "群A",
                              pinned=True, dispatch_id="m2")
        await engine.wait_idle()
        assert wallet.balances["张三"] == 200
        assert [d[1] for d in wallet.debits] == [100, 200]
        assert "改注【大】300" in env.texts()[-1]

        await engine.dispatch("大 300", "张三", "群A",
                              pinned=True, dispatch_id="m3")
        await engine.wait_idle()
        assert len(wallet.debits) == 2
        assert "无需重复" in env.texts()[-1]

        await engine.dispatch("小 50", "张三", "群A",
                              pinned=True, dispatch_id="m4")
        await engine.wait_idle()
        assert wallet.balances["张三"] == 450
        assert wallet.credits[-1][:3] == ("张三", 250, "dice_refund")
        assert "改注【小】50" in env.texts()[-1]
        await engine.close()

    run(scenario())


def test_insufficient_balance():
    async def scenario():
        wallet = FakeWallet({"张三": 50})
        engine, env, _ = make_engine(wallet=wallet)
        await engine.dispatch("猜大小", "张三", "群A")
        out = await engine.dispatch("大 100", "张三", "群A",
                                    pinned=True, dispatch_id="m1")
        assert out.consume
        await engine.wait_idle()
        assert wallet.balances["张三"] == 50
        assert wallet.debits == []
        assert "金币不足" in env.texts()[-1]
        await engine.close()

    run(scenario())


def test_bet_limits():
    async def scenario():
        wallet = FakeWallet({"张三": 500})
        engine, env, _ = make_engine(wallet=wallet)
        await engine.dispatch("猜大小", "张三", "群A")
        await engine.dispatch("大 0", "张三", "群A",
                              pinned=True, dispatch_id="m1")
        assert wallet.debits == []
        assert "投注金额需在" in env.texts()[-1]
        await engine.dispatch("大 501", "张三", "群A",
                              pinned=True, dispatch_id="m2")
        assert wallet.debits == []
        assert "投注金额需在" in env.texts()[-1]
        await engine.close()

    run(scenario())


def test_late_bet_resets_deadline():
    async def scenario():
        config = make_config(
            bet_window_seconds=30,
            late_bet_grace_seconds=10,
        )
        wallet = FakeWallet({"张三": 500})
        engine, env, _ = make_engine(config=config, wallet=wallet)
        await engine.dispatch("猜大小", "张三", "群A")
        game = engine._game
        original = game.round.deadline_at

        env.now_value = original - 5
        await engine.dispatch("大 100", "张三", "群A",
                              pinned=True, dispatch_id="m1")
        await engine.wait_idle()
        first_deadline = env.now_value + 10
        assert game.round.deadline_at == first_deadline
        assert "已重置为 10 秒" in env.texts()[-1]

        env.now_value = first_deadline - 3
        await engine.dispatch("小 100", "张三", "群A",
                              pinned=True, dispatch_id="m2")
        await engine.wait_idle()
        assert game.round.deadline_at == env.now_value + 10
        assert "已重置为 10 秒" in env.texts()[-1]
        await engine.close()

    run(scenario())


def test_bet_outside_grace_does_not_extend():
    async def scenario():
        config = make_config(
            bet_window_seconds=30,
            late_bet_grace_seconds=10,
        )
        wallet = FakeWallet({"张三": 500})
        engine, env, _ = make_engine(config=config, wallet=wallet)
        await engine.dispatch("猜大小", "张三", "群A")
        game = engine._game
        original = game.round.deadline_at

        env.now_value = original - 15
        await engine.dispatch("大 100", "张三", "群A",
                              pinned=True, dispatch_id="m1")
        await engine.wait_idle()
        assert game.round.deadline_at == original
        assert "已重置" not in env.texts()[-1]

        env.now_value = original - 5
        await engine.dispatch("大 0", "张三", "群A",
                              pinned=True, dispatch_id="m2")
        assert game.round.deadline_at == original
        assert "投注金额需在" in env.texts()[-1]
        await engine.close()

    run(scenario())


def test_settle_big_win_and_lose():
    async def scenario():
        env = Env(die=5)
        wallet = FakeWallet()
        engine, _, _ = make_engine(env=env, wallet=wallet)
        await engine.dispatch("猜大小", "张三", "群A")
        await engine.dispatch("大 300", "张三", "群A",
                              pinned=True, dispatch_id="m1")
        await engine.dispatch("小 200", "李四", "群A",
                              pinned=True, dispatch_id="m2")

        await engine._settle(engine._game.round.round_id)

        assert wallet.balances["张三"] == 1300
        assert wallet.balances["李四"] == 800
        assert wallet.credits == [
            ("张三", 600, "dice_win",
             wallet.credits[0][3]),
        ]
        result = env.texts()[-1]
        assert "第 1 轮开奖" in result
        assert "【大】" in result
        assert "+300" in result
        assert "-200" in result
        assert "金币榜" not in result
        assert "\n\n🎲 第 2 轮开始" in result
        assert "单注 1~500 金币" in result
        assert engine._game is not None
        assert engine._game.round.number == 2
        await engine.close()

    run(scenario())


def test_settle_small_win():
    async def scenario():
        env = Env(die=2)
        wallet = FakeWallet()
        engine, _, _ = make_engine(env=env, wallet=wallet)
        await engine.dispatch("猜大小", "张三", "群A")
        await engine.dispatch("大 100", "张三", "群A",
                              pinned=True, dispatch_id="m1")
        await engine.dispatch("小 100", "李四", "群A",
                              pinned=True, dispatch_id="m2")
        await engine._settle(engine._game.round.round_id)
        assert wallet.balances["张三"] == 900
        assert wallet.balances["李四"] == 1100
        assert "【小】" in env.texts()[-1]
        await engine.close()

    run(scenario())


def test_no_bets_ends_game():
    async def scenario():
        engine, env, _ = make_engine()
        await engine.dispatch("猜大小", "张三", "群A")
        await engine._settle(engine._game.round.round_id)
        assert engine._game is None
        assert "无人下注" in env.texts()[-1]
        assert env.unpins == 1

    run(scenario())


def test_end_refunds_bets():
    async def scenario():
        wallet = FakeWallet()
        engine, env, _ = make_engine(wallet=wallet)
        await engine.dispatch("猜大小", "张三", "群A")
        await engine.dispatch("大 100", "张三", "群A",
                              pinned=True, dispatch_id="m1")
        await engine.dispatch("小 200", "李四", "群A",
                              pinned=True, dispatch_id="m2")
        await engine.wait_idle()
        before = len(env.sent)

        out = await engine.dispatch("结束骰子", "张三", "群A",
                                    pinned=True, dispatch_id="m3")
        assert out.consume and out.pin is False and out.state == "idle"
        assert engine._game is None
        assert wallet.balances["张三"] == 1000
        assert wallet.balances["李四"] == 1000
        refund_reasons = [c[2] for c in wallet.credits]
        assert refund_reasons == ["dice_end_refund", "dice_end_refund"]
        assert len(env.sent) == before + 1
        assert "已退还 2 笔" in env.texts()[-1]
        assert env.unpins == 0

    run(scenario())


def test_end_without_game():
    async def scenario():
        engine, env, _ = make_engine()
        out = await engine.dispatch("结束骰子", "张三", "群A")
        assert out.consume
        assert "没有进行中的骰子游戏" in env.texts()[-1]

    run(scenario())


def test_chat_change_refunds_and_keeps_member_count():
    async def scenario():
        wallet = FakeWallet()
        engine, env, _ = make_engine(wallet=wallet)
        await engine.dispatch("猜大小", "张三", "群A(32)")
        await engine.dispatch("大 100", "张三", "群A(32)",
                              pinned=True, dispatch_id="m1")
        await engine.wait_idle()

        await engine.handle_chat_change("群A（33）")
        assert engine._game is not None
        assert wallet.balances["张三"] == 900
        assert env.unpins == 0

        before = len(env.sent)
        await engine.handle_chat_change("群B(5)")
        assert engine._game is None
        assert wallet.balances["张三"] == 1000
        assert len(env.sent) == before
        assert env.unpins == 1
        assert engine._game is None

    run(scenario())


def test_pin_expired_refunds():
    async def scenario():
        wallet = FakeWallet()
        engine, env, _ = make_engine(wallet=wallet)
        await engine.dispatch("猜大小", "张三", "群A")
        await engine.dispatch("大 100", "张三", "群A",
                              pinned=True, dispatch_id="m1")
        await engine.wait_idle()
        await engine.handle_pin_expired()
        assert engine._game is None
        assert wallet.balances["张三"] == 1000
        assert "连接中断" in env.texts()[-1]
        assert "已退还 1 笔" in env.texts()[-1]

    run(scenario())


def test_recover_on_pinned_offer():
    async def scenario():
        wallet = FakeWallet()
        engine, env, _ = make_engine(wallet=wallet)
        out = await engine.dispatch(
            "大 100", "张三", "群A",
            pinned=True, dispatch_id="m1", recover=True,
        )
        assert out.consume and out.pin is True
        await engine.wait_idle()
        assert engine._game is not None
        assert wallet.balances["张三"] == 900
        assert "已恢复骰子游戏" in env.texts()[0]
        assert "单注 1~500 金币" in env.texts()[0]
        assert "下注【大】100" in env.texts()[1]
        await engine.close()

    run(scenario())


def test_recover_with_start_command_does_not_double_start():
    async def scenario():
        engine, env, _ = make_engine()
        await engine.dispatch(
            "猜大小", "张三", "群A",
            pinned=True, dispatch_id="m1", recover=True,
        )
        assert "骰子猜大小开始" in env.texts()[-1]
        assert all("已恢复" not in text for text in env.texts())
        await engine.close()

    run(scenario())


def test_balance_and_rank_commands_pass_through():
    async def scenario():
        engine, env, _ = make_engine()

        for text in ("我的金币", "金币", "余额", "金币榜"):
            out = await engine.dispatch(text, "张三", "群A",
                                        dispatch_id=f"m-{text}")
            assert out.consume is False
        assert env.sent == []

        out = await engine.dispatch("帮助", "张三", "群A")
        assert out.consume
        assert "猜大小" in env.texts()[-1]

    run(scenario())


def test_unrelated_message_rewrites():
    async def scenario():
        engine, env, _ = make_engine()
        out = await engine.dispatch("今天吃什么", "张三", "群A")
        assert out.consume is False
        assert env.sent == []

    run(scenario())


def test_timer_settles_automatically():
    async def scenario():
        config = make_config(bet_window_seconds=0.02)
        wallet = FakeWallet()
        engine, env, _ = make_engine(config=config, wallet=wallet)
        await engine.dispatch("猜大小", "张三", "群A")
        await engine.dispatch("大 100", "张三", "群A",
                              pinned=True, dispatch_id="m1")
        await asyncio.sleep(0.2)
        assert any("第 1 轮开奖" in text for text in env.texts())
        assert any("第 2 轮开始" in text for text in env.texts())
        # 第 2 轮同样在窗口后无人下注结束；时序慢时可能仍停在第 2 轮。
        assert engine._game is None or engine._game.round.number >= 2
        await engine.close()

    run(scenario())


class BlockingWallet(FakeWallet):
    """钱包调用挂起，直到 release，用于模拟慢数据服务。"""

    def __init__(self, balances=None):
        super().__init__(balances)
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def debit(self, group, player, amount, idempotency_key):
        self.started.set()
        await self.release.wait()
        return await super().debit(
            group, player, amount, idempotency_key
        )

    async def credit(self, group, player, amount, reason,
                     idempotency_key):
        self.started.set()
        await self.release.wait()
        return await super().credit(
            group, player, amount, reason, idempotency_key
        )


def test_slow_wallet_does_not_block_offer_reply():
    async def scenario():
        wallet = BlockingWallet({"张三": 500})
        engine, env, _ = make_engine(wallet=wallet)
        await engine.dispatch("猜大小", "张三", "群A")

        out = await asyncio.wait_for(
            engine.dispatch("大 100", "张三", "群A",
                            pinned=True, dispatch_id="m1"),
            timeout=0.2,
        )
        assert out.consume and out.pin is True
        await asyncio.wait_for(wallet.started.wait(), 1)
        assert engine._game.round.pending_bets == 1

        wallet.release.set()
        await engine.wait_idle()
        assert wallet.balances["张三"] == 400
        assert "下注【大】100" in env.texts()[-1]
        await engine.close()

    run(scenario())


def test_second_bet_not_blocked_by_slow_previous_bet():
    async def scenario():
        wallet = BlockingWallet({"张三": 500, "李四": 1000})
        engine, _, _ = make_engine(wallet=wallet)
        await engine.dispatch("猜大小", "张三", "群A")
        await engine.dispatch("大 100", "张三", "群A",
                              pinned=True, dispatch_id="m1")
        await asyncio.wait_for(wallet.started.wait(), 1)

        out = await asyncio.wait_for(
            engine.dispatch("小 100", "李四", "群A",
                            pinned=True, dispatch_id="m2"),
            timeout=0.2,
        )
        assert out.consume and out.pin is True

        wallet.release.set()
        await engine.wait_idle()
        assert wallet.balances["张三"] == 400
        assert wallet.balances["李四"] == 900
        await engine.close()

    run(scenario())


def test_settle_waits_for_slow_bet():
    async def scenario():
        wallet = BlockingWallet({"张三": 500})
        engine, env, _ = make_engine(wallet=wallet)
        await engine.dispatch("猜大小", "张三", "群A")
        round_id = engine._game.round.round_id
        await engine.dispatch("大 100", "张三", "群A",
                              pinned=True, dispatch_id="m1")

        settle = asyncio.create_task(engine._settle(round_id))
        await asyncio.sleep(0.05)
        assert not settle.done()

        wallet.release.set()
        await asyncio.wait_for(settle, 1)
        assert wallet.balances["张三"] == 600
        assert any("第 1 轮开奖" in text for text in env.texts())
        await engine.close()

    run(scenario())


def test_bet_dropped_when_round_already_closed():
    async def scenario():
        wallet = BlockingWallet({"张三": 500})
        engine, env, _ = make_engine(wallet=wallet)
        await engine.dispatch("猜大小", "张三", "群A")
        await engine.dispatch("大 100", "张三", "群A",
                              pinned=True, dispatch_id="m1")
        # 慢下注还没落账时结束游戏：不应扣款，且要告知玩家。
        await engine.dispatch("结束骰子", "张三", "群A",
                              pinned=True, dispatch_id="m2")
        wallet.release.set()
        await engine.wait_idle()
        assert wallet.balances["张三"] == 500
        assert "本次下注未生效" in env.texts()[-1]
        await engine.close()

    run(scenario())
