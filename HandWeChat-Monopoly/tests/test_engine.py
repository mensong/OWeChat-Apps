# -*- coding: utf-8 -*-
"""规则引擎单元测试。"""

from __future__ import annotations

import pytest

from monopoly.board import BOARD, GROUPS, tile
from monopoly.engine import Engine, RuleError
from monopoly.models import PHASE_FINISHED, PHASE_LOBBY, PHASE_PLAYING, GameState, Player


class FixedRng:
    def __init__(self, value: int = 1) -> None:
        self.value = value

    def randint(self, low: int, high: int) -> int:
        return max(low, min(self.value, high))

    def shuffle(self, items) -> None:
        return None


class SeqRng(FixedRng):
    def __init__(self, values: list[int]) -> None:
        super().__init__()
        self.values = list(values)

    def randint(self, low: int, high: int) -> int:
        value = self.values.pop(0)
        return max(low, min(value, high))


def make_state(names: tuple[str, ...] = ("张三", "李四")) -> GameState:
    state = GameState(chat_title="测试群", host=names[0])
    for name in names:
        state.players.append(Player(name=name, cash=1500))
    state.phase = PHASE_PLAYING
    state.chance_order = list(range(16))
    state.chest_order = list(range(16))
    return state


def test_board_layout() -> None:
    assert len(BOARD) == 28
    kinds = [item.kind for item in BOARD]
    assert kinds.count("property") == 14
    assert kinds.count("railroad") == 2
    assert kinds.count("utility") == 2
    for indices in GROUPS.values():
        for index in indices:
            assert tile(index).kind == "property"


def test_start_game() -> None:
    state = GameState(chat_title="测试群", host="张三")
    engine = Engine(state, rng=FixedRng(1))
    engine.add_player("张三")
    engine.add_player("李四")
    assert state.phase == PHASE_LOBBY
    msgs = engine.start_game()
    assert state.phase == PHASE_PLAYING
    assert all(player.cash == 1500 for player in state.players)
    assert state.current_player.name == "张三"
    assert any("游戏开始" in msg for msg in msgs)


def test_unlimited_players() -> None:
    state = GameState(chat_title="测试群", host="P0")
    engine = Engine(state)
    for index in range(6):
        engine.add_player(f"P{index}", max_players=0)
    assert len(state.players) == 6


def test_move_collects_go() -> None:
    state = make_state()
    state.players[0].position = 26
    engine = Engine(state, rng=SeqRng([1, 1]))
    engine.roll("张三")
    assert state.players[0].position == 0
    assert state.players[0].cash == 1700


def test_monopoly_double_rent() -> None:
    state = make_state()
    state.deed(1).owner = "张三"
    state.deed(3).owner = "张三"
    state.turn = 1
    engine = Engine(state, rng=SeqRng([1, 2]))
    msgs = engine.roll("李四")
    assert state.players[1].position == 3
    assert state.players[1].cash == 1492
    assert state.players[0].cash == 1508
    assert any("租金 8" in msg for msg in msgs)


def test_house_rent() -> None:
    state = make_state()
    state.deed(1).owner = "张三"
    state.deed(3).owner = "张三"
    state.deed(3).houses = 2
    state.turn = 1
    engine = Engine(state, rng=SeqRng([1, 2]))
    engine.roll("李四")
    # 波罗的海大道 2 栋房租金 60
    assert state.players[1].cash == 1440


def test_railroad_rent() -> None:
    state = make_state()
    state.deed(5).owner = "张三"
    state.deed(16).owner = "张三"
    state.turn = 1
    engine = Engine(state, rng=SeqRng([1, 4]))
    engine.roll("李四")
    assert state.players[1].position == 5
    # 两座铁路租金 50
    assert state.players[1].cash == 1450


def test_utility_rent() -> None:
    state = make_state()
    state.deed(11).owner = "张三"
    state.turn = 1
    state.players[1].position = 9
    engine = Engine(state, rng=SeqRng([1, 1]))
    engine.roll("李四")
    assert state.players[1].position == 11
    # 单个公用事业：骰子 2 点 * 4 = 8
    assert state.players[1].cash == 1492


def test_jail_third_turn_pays_and_moves() -> None:
    state = make_state()
    player = state.players[0]
    player.in_jail = True
    player.jail_turns = 2
    player.position = 7
    engine = Engine(state, rng=SeqRng([2, 3]))
    msgs = engine.roll("张三")
    assert player.cash == 1450
    assert player.in_jail is False
    assert player.position == 12
    assert any("强制支付" in msg for msg in msgs)


def test_jail_doubles_escapes() -> None:
    state = make_state()
    player = state.players[0]
    player.in_jail = True
    player.jail_turns = 0
    player.position = 7
    engine = Engine(state, rng=SeqRng([3, 3]))
    engine.roll("张三")
    assert player.in_jail is False
    assert player.position == 13


def test_build_requires_monopoly() -> None:
    state = make_state()
    state.deed(1).owner = "张三"
    engine = Engine(state, rng=FixedRng(1))
    with pytest.raises(RuleError):
        engine.build("张三", "地中海大道")


def test_build_even_rule() -> None:
    state = make_state()
    state.deed(1).owner = "张三"
    state.deed(3).owner = "张三"
    engine = Engine(state, rng=FixedRng(1))
    engine.build("张三", "地中海大道")
    assert state.deed(1).houses == 1
    with pytest.raises(RuleError):
        engine.build("张三", "地中海大道")
    engine.build("张三", "波罗的海大道")
    assert state.deed(3).houses == 1
    engine.build("张三", "地中海大道")
    assert state.deed(1).houses == 2


def test_mortgage_and_unmortgage() -> None:
    state = make_state()
    state.deed(25).owner = "张三"
    engine = Engine(state, rng=FixedRng(1))
    engine.mortgage("张三", "伊利诺伊大道")
    assert state.deed(25).mortgaged is True
    assert state.players[0].cash == 1620
    engine.unmortgage("张三", "伊利诺伊大道")
    assert state.deed(25).mortgaged is False
    assert state.players[0].cash == 1488


def test_mortgaged_property_no_rent() -> None:
    state = make_state()
    state.deed(3).owner = "张三"
    state.deed(3).mortgaged = True
    state.turn = 1
    engine = Engine(state, rng=SeqRng([1, 2]))
    engine.roll("李四")
    assert state.players[1].cash == 1500


def test_bankruptcy_transfers_assets_and_finishes() -> None:
    state = make_state()
    state.deed(25).owner = "李四"
    state.deed(25).houses = 5
    state.players[0].cash = 10
    state.players[0].position = 19
    engine = Engine(state, rng=SeqRng([1, 5]))
    msgs = engine.roll("张三")
    assert state.players[0].bankrupt is True
    assert state.phase == PHASE_FINISHED
    assert state.winner == "李四"
    assert state.players[1].cash == 1510
    assert any("破产" in msg for msg in msgs)


def test_three_doubles_jails() -> None:
    state = make_state()
    engine = Engine(state, rng=SeqRng([2, 2, 2, 2, 2, 2]))
    engine.roll("张三")
    assert state.pending is None
    engine.roll("张三")
    assert state.pending is not None
    engine.decline("张三")
    engine.roll("张三")
    player = state.players[0]
    assert player.in_jail is True
    assert player.position == 7


def test_chance_advance_to_go() -> None:
    state = make_state()
    state.players[0].position = 15
    state.chest_order = [0] + list(range(1, 16))
    state.chest_pos = 0
    engine = Engine(state, rng=SeqRng([1, 1]))
    engine.roll("张三")
    assert state.players[0].position == 0
    assert state.players[0].cash == 1700


def test_nearest_railroad_from_chance() -> None:
    state = make_state()
    state.players[0].position = 6
    state.chance_order = [4] + list(range(0, 4)) + list(range(5, 16))
    state.chance_pos = 0
    engine = Engine(state, rng=SeqRng([1, 2]))
    engine.roll("张三")
    assert state.players[0].position == 16
    assert state.pending is not None
    assert state.pending["tile"] == 16


def test_end_turn_switches_player() -> None:
    state = make_state()
    engine = Engine(state, rng=SeqRng([1, 2]))
    engine.roll("张三")
    if state.pending is not None:
        engine.decline("张三")
    engine.end_turn("张三")
    assert state.current_player.name == "李四"
    assert state.rolled is False


def test_round_limit_finishes_by_assets() -> None:
    state = make_state()
    engine = Engine(state, rng=FixedRng(1), max_rounds=1)
    engine.roll("张三")
    engine.end_turn("张三")
    assert state.phase == PHASE_PLAYING
    engine.roll("李四")
    engine.end_turn("李四")
    assert state.phase == PHASE_FINISHED
    assert state.winner in ("张三", "李四")


def test_solo_game_can_start_and_continue() -> None:
    state = GameState(chat_title="测试群", host="张三")
    engine = Engine(state, rng=FixedRng(1), min_players=1, max_rounds=5)
    engine.add_player("张三")
    engine.start_game()
    assert state.phase == PHASE_PLAYING
    engine.roll("张三")
    if state.pending is not None:
        engine.decline("张三")
    engine.end_turn("张三")
    assert state.phase == PHASE_PLAYING
    assert state.round_no == 2
    assert state.current_player.name == "张三"
