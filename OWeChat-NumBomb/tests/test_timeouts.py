# -*- coding: utf-8 -*-
"""超时规则测试，覆盖验收用例 10、11（使用极短超时时间驱动真实定时器）。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import asyncio

from helpers import FakeHooks, make_config, make_engine
from numbomb.engine import IDLE, SIGNUP, PLAYING


def test_10_signup_timeout_ends_game():
    """用例 10：报名超时自动结束并 unpin。"""
    hooks = FakeHooks(bomb=66)
    config = make_config(signup_timeout_seconds=0.05, idle_timeout_seconds=60)
    engine = make_engine(config, hooks)

    async def scenario():
        await engine.dispatch("群A", "启动数字炸弹", "张三")
        assert engine.get_state("群A").status == SIGNUP
        await asyncio.sleep(0.15)
        state = engine.get_state("群A")
        assert state.status == IDLE
        assert "数字炸弹报名超时，已自动结束。" in hooks.texts()
        assert hooks.unpinned == ["群A"]

    asyncio.run(scenario())


def test_10b_valid_action_refreshes_signup_timer():
    """有效报名刷新报名超时。"""
    hooks = FakeHooks(bomb=66)
    config = make_config(signup_timeout_seconds=0.15, idle_timeout_seconds=60)
    engine = make_engine(config, hooks)

    async def scenario():
        await engine.dispatch("群A", "启动数字炸弹", "张三")
        await asyncio.sleep(0.08)  # 超过一半超时时间
        await engine.dispatch("群A", "报名", "李四")  # 刷新计时
        await asyncio.sleep(0.08)  # 距启动已 0.16s，但距最后报名仅 0.08s
        assert engine.get_state("群A").status == SIGNUP
        await asyncio.sleep(0.2)
        assert engine.get_state("群A").status == IDLE

    asyncio.run(scenario())


def test_11_turn_timeout_remind_then_kick():
    """用例 11：先提醒，再超时踢出当前玩家，游戏继续由下一位报数。"""
    hooks = FakeHooks(bomb=66)
    config = make_config(
        turn_timeout_seconds=0.05,
        turn_remind_seconds=0.05,
        idle_timeout_seconds=60,
    )
    engine = make_engine(config, hooks)

    async def scenario():
        await engine.dispatch("群A", "启动数字炸弹", "张三")
        for name in ("张三", "李四", "王五"):
            await engine.dispatch("群A", "报名", name)
        await engine.dispatch("群A", "开始", "张三")

        await asyncio.sleep(0.08)  # 已过提醒点（0.05），未到踢出点（0.10）
        texts = hooks.texts()
        assert any("请 [@张三] 尽快报数" in t for t in texts), texts
        assert engine.get_state("群A").status == PLAYING
        assert engine.get_state("群A").reminded is True

        # 轮询等待踢出消息（避免定时器粒度导致与下一位的提醒消息竞争）
        final = None
        for _ in range(50):
            await asyncio.sleep(0.01)
            texts = hooks.texts()
            if texts[-1].startswith("【张三】 超时未报数"):
                final = texts[-1]
                break
        assert final == (
            "【张三】 超时未报数，已被踢出游戏[炸弹]。"
            "请 [@李四]（第1位）回复 0~100 范围内的一个数。"
        )
        state = engine.get_state("群A")
        assert state.status == PLAYING
        assert "张三" not in state.players
        assert state.order == ["李四", "王五"]
        assert state.current_user_id == "李四"
        assert state.reminded is False
        assert hooks.unpinned == []

    asyncio.run(scenario())


def test_11c_turn_timeout_kick_last_player_ends_game():
    """踢到只剩 1 人时无法继续，自动结束游戏。"""
    hooks = FakeHooks(bomb=66)
    config = make_config(
        turn_timeout_seconds=0.05,
        turn_remind_seconds=0.05,
        idle_timeout_seconds=60,
    )
    engine = make_engine(config, hooks)

    async def scenario():
        await engine.dispatch("群A", "启动数字炸弹", "张三")
        for name in ("张三", "李四", "王五"):
            await engine.dispatch("群A", "报名", name)
        await engine.dispatch("群A", "开始", "张三")

        # 张三超时被踢，剩李四、王五，轮到李四
        await asyncio.sleep(0.15)
        state = engine.get_state("群A")
        assert state.status == PLAYING
        assert state.order == ["李四", "王五"]

        # 李四再超时被踢，仅剩王五，游戏结束
        await asyncio.sleep(0.15)
        state = engine.get_state("群A")
        assert state.status == IDLE
        assert hooks.texts()[-1] == (
            "【李四】 超时未报数，已被踢出游戏[炸弹]。仅剩1名玩家，数字炸弹已结束。"
        )
        assert hooks.unpinned == ["群A"]

    asyncio.run(scenario())


def test_11b_valid_guess_cancels_turn_timer():
    """当前玩家有效报数后取消本轮计时，进入下一轮。"""
    hooks = FakeHooks(bomb=66)
    config = make_config(
        turn_timeout_seconds=0.08,
        turn_remind_seconds=0.08,
        idle_timeout_seconds=60,
    )
    engine = make_engine(config, hooks)

    async def scenario():
        await engine.dispatch("群A", "启动数字炸弹", "张三")
        for name in ("张三", "李四", "王五"):
            await engine.dispatch("群A", "报名", name)
        await engine.dispatch("群A", "开始", "张三")

        await asyncio.sleep(0.05)
        await engine.dispatch("群A", "50", "张三")  # 有效报数，重置计时
        assert engine.get_state("群A").current_index == 1
        await asyncio.sleep(0.06)  # 若未重置此刻早已提醒/判负
        state = engine.get_state("群A")
        assert state.status == PLAYING
        assert state.reminded is False

    asyncio.run(scenario())


def test_idle_timeout_backstop():
    """全局空闲超时兜底清理。"""
    hooks = FakeHooks(bomb=66)
    config = make_config(
        signup_timeout_seconds=60,
        idle_timeout_seconds=0.1,
    )
    engine = make_engine(config, hooks)

    async def scenario():
        await engine.dispatch("群A", "启动数字炸弹", "张三")
        await asyncio.sleep(0.2)
        assert engine.get_state("群A").status == IDLE
        assert hooks.texts()[-1] == "数字炸弹长时间无操作，已自动结束。"

    asyncio.run(scenario())
