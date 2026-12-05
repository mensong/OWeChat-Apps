"""K 线图绘制测试。"""
from __future__ import annotations

from stock_game.chart import (LEFT, RIGHT, build_candles, candle_centers,
                              close_line_runs, daily_time_ticks,
                              render_kline)


def test_build_candles_groups_by_ticks():
    points = [(index, 100 + index) for index in range(25)]
    candles = build_candles(points, ticks_per_candle=12, max_candles=40)
    assert candles == [
        (0, 100.0, 111.0, 100.0, 111.0),
        (1, 112.0, 123.0, 112.0, 123.0),
        (2, 124.0, 124.0, 124.0, 124.0),
    ]


def test_build_candles_limits_window():
    points = [(index, 100 + index) for index in range(100)]
    candles = build_candles(points, ticks_per_candle=10, max_candles=5)
    assert [candle[0] for candle in candles] == [0, 1, 2, 3, 4]
    assert candles[-1][4] == 149.0


def test_build_candles_keeps_time_gaps():
    points = [(index, 100 + index) for index in range(12)]
    points += [(120 + index, 200 + index) for index in range(12)]
    candles = build_candles(points, ticks_per_candle=12, max_candles=144)
    assert [candle[0] for candle in candles] == [0, 10]


def test_render_price_kline():
    points = [(index, 100 + index) for index in range(30)]
    image = render_kline(points, "F001 云岭白酒", "现价 1.29 金币",
                         value_kind="price", ticks_per_candle=3,
                         max_candles=20)
    assert image is not None
    assert image.startswith(b"\x89PNG")
    assert len(image) < 1024 * 1024


def test_render_index_kline():
    points = [(index, 990.0 + index * 0.5) for index in range(30)]
    image = render_kline(points, "本群指数", "指数 1004.5（+0.45%）",
                         value_kind="index", ticks_per_candle=3,
                         max_candles=20)
    assert image is not None
    assert image.startswith(b"\x89PNG")


def test_close_line_runs_break_on_gaps():
    candles = [
        (0, 100.0, 102.0, 99.0, 101.0),
        (1, 101.0, 103.0, 100.0, 102.0),
        (5, 102.0, 104.0, 101.0, 103.0),
        (6, 103.0, 105.0, 102.0, 104.0),
    ]
    runs = close_line_runs(candles)
    assert [len(run) for run in runs] == [2, 2]
    assert [run[0][0] for run in runs] == [0, 5]


def test_daily_time_ticks_cover_full_day():
    ticks = daily_time_ticks()
    assert len(ticks) == 9
    assert ticks[0] == (LEFT, "00:00")
    assert ticks[4] == ((LEFT + RIGHT) / 2, "12:00")
    assert ticks[-1] == (RIGHT, "24:00")


def test_candle_centers_keep_fixed_width_and_left_align():
    partial = candle_centers(7, 144)
    full = candle_centers(144, 144)
    assert len(partial) == 7
    spacing = partial[1] - partial[0]
    assert all(abs((right - left) - spacing) < 1e-9
               for left, right in zip(partial, partial[1:]))
    assert abs(spacing - (full[1] - full[0])) < 1e-9
    assert partial[0] == full[0]
    assert partial[-1] < full[-1]


def test_render_empty_points_returns_none():
    assert render_kline([], "空", "无数据") is None
