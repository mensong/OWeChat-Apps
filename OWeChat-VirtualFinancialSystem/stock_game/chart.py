"""K 线图绘制：把 tick 价格聚合成蜡烛图，输出 PNG 字节。"""
from __future__ import annotations

import io
from pathlib import Path
from typing import Optional

from PIL import Image, ImageDraw, ImageFont

WIDTH = 820
HEIGHT = 440
LEFT = 78
RIGHT = 790
TOP = 70
BOTTOM = 385
MAX_CANDLES = 144
TIME_AXIS_STEP_HOURS = 3
CLOSE_LINE = "#6b7280"

_FONT_CANDIDATES = (
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "C:/Windows/Fonts/simsun.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
)


def _font(size: int):
    for path in _FONT_CANDIDATES:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default()


def build_candles(points: list[tuple[int, float]],
                  ticks_per_candle: int = 120,
                  max_candles: int = MAX_CANDLES
                  ) -> list[tuple[int, float, float, float, float]]:
    """按当天 tick 的绝对槽位聚合，返回 (slot, open, high, low, close)。"""
    if not points:
        return []
    step = max(1, int(ticks_per_candle))
    limit = max(1, int(max_candles))
    groups: dict[int, list[float]] = {}
    for tick, value in points:
        slot = int(tick) // step
        if 0 <= slot < limit:
            groups.setdefault(slot, []).append(float(value))
    candles = []
    for slot in sorted(groups):
        values = groups[slot]
        candles.append(
            (slot, values[0], max(values), min(values), values[-1]))
    return candles


def close_line_runs(candles: list[tuple[int, float, float, float, float]]
                    ) -> list[list[tuple[int, float, float, float, float]]]:
    """把槽位连续的蜡烛分组；时间缺口处断开收盘价折线。"""
    runs: list[list[tuple[int, float, float, float, float]]] = []
    current: list[tuple[int, float, float, float, float]] = []
    previous_slot = None
    for candle in candles:
        slot = candle[0]
        if previous_slot is not None and slot != previous_slot + 1:
            if current:
                runs.append(current)
            current = []
        current.append(candle)
        previous_slot = slot
    if current:
        runs.append(current)
    return runs


def candle_centers(count: int, max_candles: int = MAX_CANDLES,
                   left: int = LEFT, right: int = RIGHT) -> list[float]:
    """固定槽位布局：从左往右生长，数据不足时右侧留空。"""
    max_candles = max(1, int(max_candles))
    count = max(0, min(int(count), max_candles))
    slot = (right - left) / max_candles
    return [left + slot * (index + 0.5) for index in range(count)]


def daily_time_ticks(step_hours: int = TIME_AXIS_STEP_HOURS,
                     left: int = LEFT, right: int = RIGHT
                     ) -> list[tuple[float, str]]:
    """返回 00:00～24:00 的横轴刻度位置与标签。"""
    step = max(1, int(step_hours))
    span = right - left
    return [(left + span * hour / 24.0, f"{hour:02d}:00")
            for hour in range(0, 25, step)]


def _format_value(value: float, kind: str) -> str:
    if kind == "index":
        return f"{value:.2f}"
    return f"{value / 100:.2f}"


def render_kline(points: list[tuple[int, float]], title: str,
                 subtitle: str, *, value_kind: str = "price",
                 ticks_per_candle: int = 120,
                 max_candles: int = MAX_CANDLES) -> Optional[bytes]:
    """绘制 K 线图；没有数据时返回 None。"""
    candles = build_candles(points, ticks_per_candle, max_candles)
    if not candles:
        return None

    lows = [candle[3] for candle in candles]
    highs = [candle[2] for candle in candles]
    low, high = min(lows), max(highs)
    if high <= low:
        pad = 1.0 if value_kind == "index" else 1.0
        low -= pad
        high += pad
    padding = (high - low) * 0.08
    low -= padding
    high += padding

    image = Image.new("RGB", (WIDTH, HEIGHT), "#ffffff")
    draw = ImageDraw.Draw(image)
    title_font = _font(20)
    subtitle_font = _font(13)
    label_font = _font(12)

    draw.text((LEFT, 14), title, font=title_font, fill="#1f2937")
    draw.text((LEFT, 40), subtitle, font=subtitle_font, fill="#6b7280")

    def y_of(value: float) -> float:
        return TOP + (high - value) / (high - low) * (BOTTOM - TOP)

    for index in range(5):
        grid_y = TOP + (BOTTOM - TOP) * index / 4
        draw.line((LEFT, grid_y, RIGHT, grid_y), fill="#e5e7eb", width=1)
        value = high - (high - low) * index / 4
        draw.text((8, grid_y - 7), _format_value(value, value_kind),
                  font=label_font, fill="#6b7280")

    axis_font = _font(11)
    ticks = daily_time_ticks()
    for x, _ in ticks:
        draw.line((x, TOP, x, BOTTOM), fill="#f3f4f6", width=1)

    slot = (RIGHT - LEFT) / max(1, int(max_candles))
    body_width = max(2, int(slot * 0.62))
    centers = candle_centers(max_candles, max_candles)
    for slot_index, open_price, high_price, low_price, \
            close_price in candles:
        center_x = centers[slot_index]
        color = "#d64541" if close_price >= open_price else "#2e8b57"
        draw.line((center_x, y_of(high_price), center_x, y_of(low_price)),
                  fill=color, width=2)
        top = y_of(max(open_price, close_price))
        bottom = y_of(min(open_price, close_price))
        if bottom - top < 2:
            bottom = top + 2
        draw.rectangle((center_x - body_width / 2, top,
                        center_x + body_width / 2, bottom), fill=color)

    last_close = candles[-1][4]
    last_close_y = y_of(last_close)
    draw.line((LEFT, last_close_y, RIGHT, last_close_y),
              fill="#9ca3af", width=1)

    for run in close_line_runs(candles):
        points = [(centers[candle[0]], y_of(candle[4])) for candle in run]
        if len(points) >= 2:
            draw.line(points, fill=CLOSE_LINE, width=1, joint="curve")
    last_x = centers[candles[-1][0]]
    draw.ellipse((last_x - 2, last_close_y - 2,
                  last_x + 2, last_close_y + 2), fill=CLOSE_LINE)

    for x, label in ticks:
        box = draw.textbbox((0, 0), label, font=axis_font)
        width = box[2] - box[0]
        draw.text((x - width / 2, BOTTOM + 8), label,
                  font=axis_font, fill="#6b7280")
        draw.line((x, BOTTOM, x, BOTTOM + 4), fill="#9ca3af", width=1)

    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()
