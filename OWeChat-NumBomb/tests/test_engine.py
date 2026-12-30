# -*- coding: utf-8 -*-
"""游戏状态机与指令处理测试，覆盖验收用例 1~9、12、14、15。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import asyncio

from helpers import FakeHooks, make_config, make_engine, signup_and_play
from numbomb.engine import IDLE, PLAYING, SIGNUP


def _start_group(hooks: FakeHooks, group: str = "群A"):
    config = make_config()
    engine = make_engine(config, hooks)
    return config, engine


def test_1_start_and_duplicate_start():
    """用例 1：启动进入报名阶段；重复启动提示正在进行中。"""
    hooks = FakeHooks(bomb=66)
    config, engine = _start_group(hooks)
    outcome = asyncio.run(engine.dispatch("群A", "启动数字炸弹", "张三"))

    assert outcome.consume is True
    assert outcome.pin is True
    state = engine.get_state("群A")
    assert state.status == SIGNUP
    assert hooks.sent[-1][1].startswith("数字炸弹已启动！")

    asyncio.run(engine.dispatch("群A", "启动数字炸弹", "李四"))
    assert hooks.texts()[-1] == "数字炸弹游戏正在进行中……"
    assert engine.get_state("群A").status == SIGNUP


def test_2_begin_with_3_players_range_100():
    """用例 2：3 人报名后开始，范围 0~100，提示第1位玩家。"""
    hooks = FakeHooks(bomb=66)
    config, engine = _start_group(hooks)
    asyncio.run(engine.dispatch("群A", "启动数字炸弹", "张三"))
    for name in ("张三", "李四", "王五"):
        asyncio.run(engine.dispatch("群A", "报名", name))
    asyncio.run(engine.dispatch("群A", "开始", "张三"))

    state = engine.get_state("群A")
    assert state.status == PLAYING
    assert state.low == 0 and state.high == 100
    assert state.bomb == 66
    last = hooks.texts()[-1]
    assert "本轮范围 0~100" in last
    assert "[@张三]（第1位）" in last

    # 开始后锁定：报名/取消报名被拒绝
    asyncio.run(engine.dispatch("群A", "报名", "赵六"))
    assert hooks.texts()[-1] == "游戏已开始，无法报名或取消报名。"
    asyncio.run(engine.dispatch("群A", "开始", "张三"))
    assert hooks.texts()[-1] == "当前不在报名阶段，无法开始。"


def test_2b_repeat_signup():
    """重复报名提示当前人数。"""
    hooks = FakeHooks()
    _, engine = _start_group(hooks)
    asyncio.run(engine.dispatch("群A", "启动数字炸弹", "张三"))
    asyncio.run(engine.dispatch("群A", "报名", "张三"))
    asyncio.run(engine.dispatch("群A", "报名", "张三"))
    assert hooks.texts()[-1] == "你已报名，当前报名人数：1。"
    asyncio.run(engine.dispatch("群A", "取消报名", "张三"))
    assert hooks.texts()[-1] == "【张三】 已取消报名，当前报名人数：0。"
    asyncio.run(engine.dispatch("群A", "取消报名", "张三"))
    assert hooks.texts()[-1] == "你当前没有报名。"


def test_3_begin_with_5_players_range_200():
    """用例 3：5 人报名后开始，范围 0~200。"""
    hooks = FakeHooks(bomb=150)
    _, engine = _start_group(hooks)
    asyncio.run(engine.dispatch("群A", "启动数字炸弹", "张三"))
    for name in ("张三", "李四", "王五", "赵六", "钱七"):
        asyncio.run(engine.dispatch("群A", "报名", name))
    asyncio.run(engine.dispatch("群A", "开始", "张三"))

    state = engine.get_state("群A")
    assert state.high == 200
    assert "本轮范围 0~200" in hooks.texts()[-1]


def test_begin_not_enough_players():
    """人数不足无法开始。"""
    hooks = FakeHooks()
    _, engine = _start_group(hooks)
    asyncio.run(engine.dispatch("群A", "启动数字炸弹", "张三"))
    asyncio.run(engine.dispatch("群A", "报名", "张三"))
    asyncio.run(engine.dispatch("群A", "报名", "李四"))
    asyncio.run(engine.dispatch("群A", "开始", "张三"))
    assert hooks.texts()[-1] == "当前报名人数不足3人，无法开始。"
    assert engine.get_state("群A").status == SIGNUP


def test_4_not_current_player_guess():
    """用例 4：非当前玩家报数只提示，状态不变。"""
    hooks = FakeHooks(bomb=66)
    _, engine = _start_group(hooks)
    asyncio.run(signup_and_play(engine, hooks))

    state_before = engine.get_state("群A")
    low_before, high_before, index_before = state_before.low, state_before.high, state_before.current_index
    last_action_before = state_before.last_action_at

    asyncio.run(engine.dispatch("群A", "50", "李四"))
    assert "还没轮到你" in hooks.texts()[-1]
    state = engine.get_state("群A")
    assert (state.low, state.high) == (low_before, high_before)
    assert state.current_index == index_before
    assert state.last_action_at == last_action_before


def test_5_out_of_range_guess():
    """用例 5：范围外报数提示错误，不轮转。"""
    hooks = FakeHooks(bomb=66)
    _, engine = _start_group(hooks)
    asyncio.run(signup_and_play(engine, hooks))

    asyncio.run(engine.dispatch("群A", "150", "张三"))
    assert "请输入当前范围 0~100 内的整数" in hooks.texts()[-1]
    state = engine.get_state("群A")
    assert state.current_index == 0 and state.low == 0 and state.high == 100


def test_parse_fail_with_baosu_prefix():
    """兼容 “报数 50” 格式；解析失败提示。"""
    hooks = FakeHooks(bomb=66)
    _, engine = _start_group(hooks)
    asyncio.run(signup_and_play(engine, hooks))

    asyncio.run(engine.dispatch("群A", "报数 50", "张三"))
    # 报数回复与下一位提示合并为一条消息
    assert "报数 50，小了" in hooks.texts()[-1]
    # 有效报数后轮转到李四，由当前玩家发解析失败的消息
    asyncio.run(engine.dispatch("群A", "报数 abc", "李四"))
    assert hooks.texts()[-1] == "请回复当前范围 51~100 内的一个整数。"
    state = engine.get_state("群A")
    assert state.low == 51  # 解析失败不轮转、不更新范围


def test_6_guess_smaller_rotates():
    """用例 6：报小更新下限并轮转。"""
    hooks = FakeHooks(bomb=66)
    _, engine = _start_group(hooks)
    asyncio.run(signup_and_play(engine, hooks))

    asyncio.run(engine.dispatch("群A", "50", "张三"))
    assert "【张三】 报数 50，小了。当前范围 51~100。\n请 [@李四]（第2位）回复 51~100 范围内的一个数。" == hooks.texts()[-1]
    state = engine.get_state("群A")
    assert state.low == 51 and state.high == 100 and state.current_index == 1


def test_7_guess_bigger_rotates():
    """用例 7：报大更新上限并轮转。"""
    hooks = FakeHooks(bomb=66)
    _, engine = _start_group(hooks)
    asyncio.run(signup_and_play(engine, hooks))

    asyncio.run(engine.dispatch("群A", "80", "张三"))
    assert "【张三】 报数 80，大了。当前范围 0~79。\n请 [@李四]（第2位）回复 0~79 范围内的一个数。" == hooks.texts()[-1]
    state = engine.get_state("群A")
    assert state.high == 79 and state.current_index == 1


def test_auto_bomb_when_range_collapses():
    """范围收缩到只剩炸弹时，下一位玩家自动判负，不再需要报数。"""
    hooks = FakeHooks(bomb=66)
    _, engine = _start_group(hooks)
    asyncio.run(signup_and_play(engine, hooks))

    # 未收缩时仍正常提示下一位
    asyncio.run(engine.dispatch("群A", "65", "张三"))
    assert "【张三】 报数 65，小了。当前范围 66~100。\n请 [@李四]（第2位）回复 66~100 范围内的一个数。" == hooks.texts()[-1]

    # 李四报 67 后范围只剩 66（炸弹），王五自动判负
    asyncio.run(engine.dispatch("群A", "67", "李四"))
    texts = hooks.texts()
    assert "【王五】 用户被 【李四】 扔了一个炸弹[炸弹]炸死。\n游戏结束\n惩罚[@王五]：做3个深蹲。" == texts[-2]
    assert texts[-1] == "发送“启动数字炸弹”可开始新一局。"
    state = engine.get_state("群A")
    assert state.status == IDLE
    assert state.bomb is None and state.players == {}
    assert hooks.unpinned == ["群A"]


def test_8_bomb_hit_settlement():
    """用例 8：报中炸弹公布炸弹、发惩罚、unpin、清状态。"""
    hooks = FakeHooks(bomb=66)
    _, engine = _start_group(hooks)
    asyncio.run(signup_and_play(engine, hooks))

    asyncio.run(engine.dispatch("群A", "66", "张三"))
    texts = hooks.texts()
    assert "【张三】 报数 66，踩中数字炸弹[炸弹]！炸弹数字是 66。游戏结束。\n惩罚[@张三]：做3个深蹲。" == texts[-2]
    assert texts[-1] == "发送“启动数字炸弹”可开始新一局。"
    state = engine.get_state("群A")
    assert state.status == IDLE
    assert state.bomb is None and state.players == {}
    assert hooks.unpinned == ["群A"]


def test_9_force_end():
    """用例 9：游戏中强制结束。"""
    hooks = FakeHooks(bomb=66)
    _, engine = _start_group(hooks)
    asyncio.run(signup_and_play(engine, hooks))

    outcome = asyncio.run(engine.dispatch("群A", "结束数字炸弹", "李四"))
    assert outcome.pin is False
    assert hooks.texts()[-1] == "数字炸弹已结束。"
    state = engine.get_state("群A")
    assert state.status == IDLE
    assert hooks.unpinned == ["群A"]


def test_end_when_idle():
    """IDLE 下结束指令提示无游戏。"""
    hooks = FakeHooks()
    _, engine = _start_group(hooks)
    outcome = asyncio.run(engine.dispatch("群A", "结束数字炸弹", "张三"))
    assert outcome.consume is True
    assert hooks.texts()[-1] == "当前没有进行中的数字炸弹。"


def test_idle_ignores_game_commands():
    """IDLE 下报名/开始/纯数字一律忽略（无改动 rewrite）。"""
    hooks = FakeHooks()
    _, engine = _start_group(hooks)
    for text in ("报名", "开始", "50", "随便聊聊"):
        outcome = asyncio.run(engine.dispatch("群A", text, "张三"))
        assert outcome.consume is False, text


def test_signup_phase_ignores_numbers():
    """SIGNUP 下纯数字忽略；无关文本不响应。"""
    hooks = FakeHooks(bomb=66)
    _, engine = _start_group(hooks)
    asyncio.run(engine.dispatch("群A", "启动数字炸弹", "张三"))
    for text in ("50", "报数 50", "哈哈"):
        outcome = asyncio.run(engine.dispatch("群A", text, "张三"))
        assert outcome.consume is False, text


def test_cancel_then_rejoin_orders_last():
    """取消后重新报名者排到末尾。"""
    hooks = FakeHooks(bomb=66)
    _, engine = _start_group(hooks)
    asyncio.run(engine.dispatch("群A", "启动数字炸弹", "张三"))
    for name in ("张三", "李四", "王五"):
        asyncio.run(engine.dispatch("群A", "报名", name))
    asyncio.run(engine.dispatch("群A", "取消报名", "张三"))
    asyncio.run(engine.dispatch("群A", "报名", "张三"))
    asyncio.run(engine.dispatch("群A", "开始", "张三"))
    assert engine.get_state("群A").order == ["李四", "王五", "张三"]


def test_help_in_game_phases():
    """帮助指令：游戏中回复用法、阶段与报名列表；IDLE 下忽略。"""
    hooks = FakeHooks(bomb=66)
    _, engine = _start_group(hooks)

    # IDLE：忽略
    outcome = asyncio.run(engine.dispatch("群A", "帮助", "张三"))
    assert outcome.consume is False
    assert hooks.sent == []

    asyncio.run(engine.dispatch("群A", "启动数字炸弹", "张三"))
    asyncio.run(engine.dispatch("群A", "报名", "张三"))
    asyncio.run(engine.dispatch("群A", "报名", "李四"))

    # SIGNUP：显示报名阶段与已报名列表
    state_before = engine.get_state("群A")
    action_before = state_before.last_action_at
    asyncio.run(engine.dispatch("群A", "帮助", "李四"))
    text = hooks.texts()[-1]
    assert "当前阶段：报名" in text
    assert "已报名(2)：张三、李四" in text
    assert "满3人后发送“开始”" in text
    # 帮助不刷新超时
    assert engine.get_state("群A").last_action_at == action_before

    asyncio.run(engine.dispatch("群A", "报名", "王五"))
    asyncio.run(engine.dispatch("群A", "开始", "张三"))

    # PLAYING：显示报数阶段、当前范围与轮到谁
    asyncio.run(engine.dispatch("群A", "帮助", "张三"))
    text = hooks.texts()[-1]
    assert "当前阶段：报数" in text
    assert "当前范围 0~100" in text
    assert "轮到 【张三】（第1位）" in text
    assert "已报名(3)：张三、李四、王五" in text

    # 帮助不轮转、不改范围
    state = engine.get_state("群A")
    assert state.current_index == 0 and state.low == 0 and state.high == 100


def test_12_multi_group_isolated():
    """用例 12：多群同时进行，状态互不影响。"""
    hooks = FakeHooks(bomb=66)
    _, engine = _start_group(hooks)
    asyncio.run(signup_and_play(engine, hooks, group="群A"))
    asyncio.run(signup_and_play(engine, hooks, group="群B", players=("甲", "乙", "丙")))

    asyncio.run(engine.dispatch("群A", "50", "张三"))
    asyncio.run(engine.dispatch("群B", "20", "甲"))
    state_a = engine.get_state("群A")
    state_b = engine.get_state("群B")
    assert state_a.low == 51 and state_a.high == 100
    assert state_b.low == 21 and state_b.high == 100
    assert state_a.current_nickname == "李四"
    assert state_b.current_nickname == "乙"

    # 一个群强制结束不影响另一个群
    asyncio.run(engine.dispatch("群A", "结束数字炸弹", "张三"))
    assert engine.get_state("群A").status == IDLE
    assert engine.get_state("群B").status == PLAYING


def test_14_pin_fail_aborts_startup():
    """用例 14：pin 失败不进入报名阶段并提示失败。"""
    hooks = FakeHooks(pin_ok=False, bomb=66)
    _, engine = _start_group(hooks)
    outcome = asyncio.run(engine.dispatch("群A", "启动数字炸弹", "张三"))
    assert outcome.pin is None
    assert hooks.texts()[-1] == "数字炸弹启动失败，请稍后重试。"
    assert engine.get_state("群A").status == IDLE


def test_midgame_consume_renews_pin():
    """游戏进行中的 consume 显式携带 pin=true 续期（实测网关不自动续期）。"""
    hooks = FakeHooks(bomb=66)
    _, engine = _start_group(hooks)
    asyncio.run(signup_and_play(engine, hooks))

    # 游戏中的报数：续期置顶
    outcome = asyncio.run(engine.dispatch("群A", "50", "张三"))
    assert outcome.consume is True
    assert outcome.pin is True
    assert engine.get_state("群A").status == PLAYING

    # 结束路径仍显式 pin=false
    outcome = asyncio.run(engine.dispatch("群A", "66", "李四"))
    assert outcome.consume is True
    assert outcome.pin is False
    assert engine.get_state("群A").status == IDLE


def test_15_restart_after_game_end():
    """用例 15：结束后可重新启动新一局。"""
    hooks = FakeHooks(bomb=66)
    _, engine = _start_group(hooks)
    asyncio.run(signup_and_play(engine, hooks))
    asyncio.run(engine.dispatch("群A", "66", "张三"))
    assert engine.get_state("群A").status == IDLE

    asyncio.run(engine.dispatch("群A", "启动数字炸弹", "张三"))
    state = engine.get_state("群A")
    assert state.status == SIGNUP
    assert state.players == {}
    assert "数字炸弹已启动！" in hooks.texts()[-1]
