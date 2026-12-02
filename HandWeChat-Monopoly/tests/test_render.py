# -*- coding: utf-8 -*-
"""棋盘渲染测试。"""

from __future__ import annotations

import pytest

from PIL import Image, ImageDraw

from monopoly.board import BOARD
from monopoly.models import Deed, GameState, Player
from monopoly.render import (
    CELL,
    GRID,
    _cell_xy,
    _edge_arrow,
    _short_name,
    board_caption,
    find_font,
    help_text,
    next_actions,
    render_board_png,
)


def test_single_ring_cells_are_unique_and_connected() -> None:
    coords = [_cell_xy(index) for index in range(len(BOARD))]
    assert len(set(coords)) == len(BOARD)
    assert all(0 <= x < GRID and 0 <= y < GRID for x, y in coords)
    for first, second in zip(coords, coords[1:]):
        assert abs(first[0] - second[0]) + abs(first[1] - second[1]) == 1
    last, first = coords[-1], coords[0]
    assert abs(last[0] - first[0]) + abs(last[1] - first[1]) == 1


def test_tile_size_is_larger_than_before() -> None:
    # 旧布局为 11x11、单格 120；28 格布局为 8x8、单格 210
    assert CELL >= 200
    assert GRID == 8


def test_render_board_png_under_limit() -> None:
    if find_font() is None:
        pytest.skip("没有可用的中文字体")
    state = GameState(chat_title="测试群", host="张三")
    state.phase = "playing"
    state.players = [
        Player(name="张三", cash=1500, position=0),
        Player(name="李四", cash=1200, position=11),
    ]
    state.deeds = {
        11: Deed(owner="李四", houses=2),
        25: Deed(owner="张三", houses=5),
        5: Deed(owner="张三", mortgaged=True),
    }
    png = render_board_png(state)
    assert png.startswith(b"\x89PNG")
    assert len(png) < 200 * 1024


def test_short_name_limits() -> None:
    assert _short_name("张三") == "张三"
    assert _short_name("是你的益达") == "是你的益..."
    assert _short_name("Alexander") == "Alexande..."
    assert _short_name("English") == "English"
    assert _short_name("张三abcd") == "张三abcd"
    assert _short_name("张三abcde") == "张三abcd..."


def test_edge_arrow_only_for_adjacent_cells() -> None:
    canvas = Image.new("RGB", (40, 40))
    draw = ImageDraw.Draw(canvas)
    assert _edge_arrow(draw, 0, 1, 10) is True
    assert _edge_arrow(draw, 5, 6, 10) is True
    assert _edge_arrow(draw, 26, 27, 10) is True
    assert _edge_arrow(draw, 27, 0, 10) is True
    assert _edge_arrow(draw, 0, 2, 10) is False


def test_render_four_players_on_one_tile() -> None:
    if find_font() is None:
        pytest.skip("没有可用的中文字体")
    state = GameState(chat_title="测试群", host="玩家一")
    state.phase = "playing"
    state.players = [
        Player(name="玩家一", cash=1500, position=0),
        Player(name="玩家二", cash=1500, position=0),
        Player(name="玩家三", cash=1500, position=0),
        Player(name="玩家四", cash=1500, position=0),
    ]
    png = render_board_png(state)
    assert png.startswith(b"\x89PNG")


def test_render_six_players_on_one_tile() -> None:
    if find_font() is None:
        pytest.skip("没有可用的中文字体")
    state = GameState(chat_title="测试群", host="玩家一")
    state.phase = "playing"
    state.players = [
        Player(name=f"玩家{index}", cash=1500, position=0) for index in range(6)
    ]
    png = render_board_png(state)
    assert png.startswith(b"\x89PNG")
    assert len(png) < 200 * 1024


def test_help_text_sections() -> None:
    text = help_text()
    assert text.startswith("帮助：")
    assert "开始大富翁：开房/开局" in text
    assert "帮：显示帮助" in text
    assert "结束大富翁：取消/结束（房主）" in text
    assert text.index("结束大富翁") > text.index("帮：显示帮助")
    assert "旧的完整指令仍可用" in text


def test_next_actions_follow_state() -> None:
    state = GameState(chat_title="测试群", host="张三")
    state.phase = "playing"
    state.players = [Player(name="张三", cash=1500, position=0)]
    assert "摇" in next_actions(state)
    state.pending = {"kind": "buy", "player": "张三", "tile": 3}
    assert "买" in next_actions(state)
    assert "过" in next_actions(state)
    state.pending = None
    state.rolled = True
    assert "建" in next_actions(state)
    assert "完" in next_actions(state)
    state.rolled = False
    state.players[0].in_jail = True
    assert "保" in next_actions(state)
    assert "卡" in next_actions(state)
    assert "；可" not in next_actions(state)


def test_board_caption_includes_next_actions() -> None:
    state = GameState(chat_title="测试群", host="张三")
    state.phase = "playing"
    state.players = [Player(name="张三", cash=1500, position=0)]
    caption = board_caption(state)
    assert "你可以" in caption
    assert "摇" in caption
    assert "[@张三]" in caption
    assert "；可" not in caption


def test_board_caption_when_finished() -> None:
    state = GameState(chat_title="测试群", host="张三")
    state.phase = "finished"
    state.winner = "李四"
    assert "对局结束" in board_caption(state)
    assert "李四" in board_caption(state)
    assert "开始大富翁" in board_caption(state)
