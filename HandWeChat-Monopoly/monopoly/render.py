# -*- coding: utf-8 -*-
"""文字状态与棋盘图渲染。"""

from __future__ import annotations

import io
import os
from functools import lru_cache
from typing import Optional

from PIL import Image, ImageColor, ImageDraw, ImageFont

from .board import (
    BOARD,
    GROUP_COLORS,
    GROUP_NAMES,
    JAIL_FINE,
    board_fill,
    tile,
)
from .models import PHASE_FINISHED, PHASE_LOBBY, PHASE_PLAYING, GameState

PLAYER_COLORS = (
    "#c0392b",
    "#2471a3",
    "#1e8449",
    "#8e44ad",
    "#d35400",
    "#16a085",
    "#b7950b",
    "#7f8c8d",
)
FONT_CANDIDATES = (
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/msyhbd.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "C:/Windows/Fonts/simsun.ttc",
    "C:/Windows/Fonts/Deng.ttf",
)


def status_text(state: GameState) -> str:
    lines = [f"大富翁 · 第 {state.round_no} 回合"]
    current = state.current_player
    if state.phase == PHASE_LOBBY:
        lines[0] = "大富翁 · 等待开始"
        lines.append(f"房主：{state.host}（{len(state.players)} 人）")
    elif current is not None:
        lines.append(f"轮到：{current.name}")
    for index, player in enumerate(state.players):
        if player.bankrupt:
            lines.append(f"{player.name}：已破产")
            continue
        item = tile(player.position)
        suffix = "（监狱）" if player.in_jail else ""
        lines.append(
            f"{player.name}：现金 {player.cash}，位置 {item.name}({player.position})"
            f"{suffix}"
        )
    if state.phase == PHASE_FINISHED and state.winner:
        lines.append(f"获胜：{state.winner}")
    return "\n".join(lines)


def lobby_text(state: GameState, max_players: int) -> str:
    names = "、".join(p.name for p in state.players) or "暂无"
    limit = f"{len(state.players)}/{max_players}" if max_players > 0 else f"{len(state.players)} 人"
    return (
        f"大富翁房间已创建，房主：{state.host}（{limit}）\n"
        f"已加入：{names}\n"
        "群成员输入「加」报名，房主输入「开始大富翁」开局"
    )


def lobby_names(state: GameState, max_players: int) -> str:
    names = "、".join(p.name for p in state.players) or "暂无"
    limit = f"{len(state.players)}/{max_players}" if max_players > 0 else f"{len(state.players)} 人"
    return f"已加入：{names}（{limit}）"


def assets_text(state: GameState, name: str, net_worth: int) -> str:
    player = state.player(name)
    if player is None:
        return "你不在本局"
    lines = [f"{name} 资产（总资产 {net_worth}，现金 {player.cash}）"]
    owned = sorted(
        (index, deed)
        for index, deed in state.deeds.items()
        if deed.owner == name
    )
    if not owned:
        lines.append("暂无地产")
        return "\n".join(lines)
    for index, deed in owned:
        item = tile(index)
        notes: list[str] = []
        if deed.houses >= 5:
            notes.append("旅馆")
        elif deed.houses:
            notes.append(f"{deed.houses} 房")
        if deed.mortgaged:
            notes.append("已抵押")
        note = f"（{'，'.join(notes)}）" if notes else ""
        lines.append(f"{item.name}({index}){note}")
    return "\n".join(lines)


def deed_text(state: GameState, index: int) -> str:
    item = tile(index)
    lines = [f"{item.name}({index})"]
    if item.kind == "property":
        lines.append(f"色组：{GROUP_NAMES[item.group]}，售价 {item.price}")
        lines.append(
            "租金：无房 {}｜1 房 {}｜2 房 {}｜3 房 {}｜4 房 {}｜旅馆 {}".format(
                *item.rents
            )
        )
        lines.append(f"建房价：{item.house_cost}（垄断且平均建造）")
    elif item.kind == "railroad":
        lines.append(f"售价 {item.price}；租金 25/50/100/200")
    elif item.kind == "utility":
        lines.append(f"售价 {item.price}；租金为骰子点数的 4 倍或 10 倍")
    else:
        lines.append("该格不可购买")
    deed = state.deeds.get(index)
    if deed is not None and deed.owner:
        notes: list[str] = []
        if deed.houses >= 5:
            notes.append("旅馆")
        elif deed.houses:
            notes.append(f"{deed.houses} 房")
        if deed.mortgaged:
            notes.append("已抵押")
        suffix = f"（{'，'.join(notes)}）" if notes else ""
        lines.append(f"当前拥有者：{deed.owner}{suffix}")
    else:
        lines.append("当前拥有者：银行")
    return "\n".join(lines)


HELP_ITEMS: tuple[tuple[str, str], ...] = (
    ("开始大富翁", "开房/开局"),
    ("加", "加入房间"),
    ("摇", "掷骰"),
    ("买", "买下当前地产"),
    ("过", "不买/放弃"),
    ("建", "建房（可带地块）"),
    ("完", "结束回合"),
    ("保", "保释出狱"),
    ("卡", "用出狱卡"),
    ("押", "抵押（可带地块）"),
    ("赎", "赎回（可带地块）"),
    ("看", "查看棋盘"),
    ("产", "查看资产"),
    ("契", "查看地契（可带地块）"),
    ("帮", "显示帮助"),
    ("结束大富翁", "取消/结束（房主）"),
)

HELP_NOTES: tuple[str, ...] = (
    "带地块：建/押/赎/契 + 地块名",
    "集齐同色组可建房，房屋需平均建造",
    "旧的完整指令仍可用",
)


def help_text() -> str:
    lines = ["帮助："]
    lines.extend(f"{command}：{description}" for command, description in HELP_ITEMS)
    lines.extend(HELP_NOTES)
    lines.append(
        f"规则：人数按配置（默认 2~4），起始 1500，经过起点领 200，监狱保释 {JAIL_FINE}"
    )
    return "\n".join(lines)


def finished_text(state: GameState) -> str:
    if state.winner:
        return f"对局结束，获胜者：{state.winner}"
    return "对局结束"


# ---------------------------------------------------------------- 棋盘图

# 28 格单圈：8x8 外圈，单格 210px
GRID = 8
CELL = 210


def _cell_xy(index: int) -> tuple[int, int]:
    if index <= 7:
        return 7 - index, 7
    if index <= 14:
        return 0, 14 - index
    if index <= 21:
        return index - 14, 0
    return 7, index - 21


def find_font(preferred: str = "") -> Optional[str]:
    if preferred and os.path.exists(preferred):
        return preferred
    for candidate in FONT_CANDIDATES:
        if os.path.exists(candidate):
            return candidate
    return None


@lru_cache(maxsize=32)
def _font(path: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(path, size)


def _text_width(text: str) -> int:
    return sum(2 if ord(char) > 127 else 1 for char in text)


def _blend(color_a: str, color_b: str, ratio: float) -> tuple[int, int, int]:
    first = ImageColor.getrgb(color_a)
    second = ImageColor.getrgb(color_b)
    return tuple(
        int(first[index] + (second[index] - first[index]) * ratio)
        for index in range(3)
    )


def _short_name(text: str, limit: int = 8) -> str:
    """中文按 2 宽、英文数字按 1 宽，总宽超过 limit 时截断并加 ...。"""
    if _text_width(text) <= limit:
        return text
    width = 0
    kept: list[str] = []
    for char in text:
        step = 2 if ord(char) > 127 else 1
        if width + step > limit:
            break
        width += step
        kept.append(char)
    return "".join(kept) + "..."


def _edge_arrow(
    draw: ImageDraw.ImageDraw,
    from_index: int,
    to_index: int,
    cell: int,
) -> bool:
    ax, ay = _cell_xy(from_index)
    bx, by = _cell_xy(to_index)
    dx = bx - ax
    dy = by - ay
    if abs(dx) + abs(dy) != 1:
        return False
    if dx:
        ex = max(ax, bx) * cell
        ey = (ay + 0.5) * cell
    else:
        ey = max(ay, by) * cell
        ex = (ax + 0.5) * cell
    tip = (ex + dx * 13, ey + dy * 13)
    left = (ex - dx * 8 - dy * 11, ey - dy * 8 + dx * 11)
    right = (ex - dx * 8 + dy * 11, ey - dy * 8 - dx * 11)
    draw.polygon([tip, left, right], fill="#1f4e79", outline="#ffffff", width=2)
    return True


def _draw_flow_arrows(draw: ImageDraw.ImageDraw, cell: int) -> None:
    total = len(BOARD)
    for index in range(total):
        _edge_arrow(draw, index, (index + 1) % total, cell)


def _draw_occupants(
    draw: ImageDraw.ImageDraw,
    state: GameState,
    cell: int,
    font_path: str,
) -> None:
    font = _font(font_path, int(cell * 0.082))
    for item in BOARD:
        occupants = [
            (index, player)
            for index, player in enumerate(state.players)
            if player.position == item.index and not player.bankrupt
        ]
        if not occupants:
            continue
        col, row = _cell_xy(item.index)
        x0 = col * cell
        y1 = (row + 1) * cell
        base_y = y1 - int(cell * 0.20)
        step = int(cell * 0.095)
        shown = occupants if len(occupants) <= 4 else occupants[:3]
        for slot, (player_index, player) in enumerate(shown):
            y = base_y - slot * step
            color = PLAYER_COLORS[player_index % len(PLAYER_COLORS)]
            draw.ellipse(
                (x0 + 16, y - 7, x0 + 30, y + 7),
                fill=color,
                outline="#ffffff",
                width=1,
            )
            draw.text(
                (x0 + 36, y),
                _short_name(player.name),
                fill="#1c1c1c",
                font=font,
                anchor="lm",
            )
        if len(occupants) > 4:
            y = base_y - len(shown) * step
            draw.ellipse(
                (x0 + 16, y - 7, x0 + 30, y + 7),
                fill="#7f8c8d",
                outline="#ffffff",
                width=1,
            )
            draw.text(
                (x0 + 36, y),
                f"另有 {len(occupants) - len(shown)} 人",
                fill="#555555",
                font=font,
                anchor="lm",
            )


def _draw_pin(draw: ImageDraw.ImageDraw, cell: int, x0: int, y0: int) -> None:
    cx = x0 + int(cell * 0.28)
    cy = y0 + int(cell * 0.155)
    radius = int(cell * 0.082)
    tip_y = y0 + int(cell * 0.295)
    draw.ellipse(
        (cx - radius - 3, cy - radius - 3, cx + radius + 3, cy + radius + 3),
        fill="#ffffff",
    )
    draw.polygon(
        [
            (cx - radius * 0.8 - 2, cy + radius * 0.5),
            (cx + radius * 0.8 + 2, cy + radius * 0.5),
            (cx, tip_y + 2),
        ],
        fill="#ffffff",
    )
    draw.ellipse(
        (cx - radius, cy - radius, cx + radius, cy + radius),
        fill="#e74c3c",
    )
    draw.polygon(
        [
            (cx - radius * 0.8, cy + radius * 0.5),
            (cx + radius * 0.8, cy + radius * 0.5),
            (cx, tip_y),
        ],
        fill="#e74c3c",
    )
    inner = radius * 0.42
    draw.ellipse(
        (cx - inner, cy - inner, cx + inner, cy + inner),
        fill="#ffffff",
    )
    dot = radius * 0.22
    draw.ellipse((cx - dot, cy - dot, cx + dot, cy + dot), fill="#e74c3c")


def next_actions(state: GameState) -> str:
    if state.phase == PHASE_FINISHED:
        return "「开始大富翁」再来一局"
    if state.phase == PHASE_LOBBY:
        return "其他人「加」，房主「开」开局"
    current = state.current_player
    if current is None:
        return "「帮」查看指令"
    if state.pending is not None:
        return "「买」或「过」「看」"
    if current.in_jail and not state.rolled:
        return "「摇」「保」「卡」「看」「产」"
    if state.rolled:
        return "「建」「押 地块」「赎 地块」「看」「产」「完」"
    if state.doubles > 0:
        return "「摇」再掷，或「完」"
    return "「摇」「看」「产」「帮」"


def _draw_center(
    draw: ImageDraw.ImageDraw,
    state: GameState,
    font_path: str,
    cell: int,
) -> None:
    left = cell
    top = cell
    right = (GRID - 1) * cell
    bottom = (GRID - 1) * cell
    draw.rounded_rectangle(
        (left + 18, top + 18, right - 18, bottom - 18),
        radius=30,
        fill="#fffdf8",
        outline="#ded6c6",
        width=3,
    )
    title_font = _font(font_path, int(cell * 0.31))
    info_font = _font(font_path, int(cell * 0.155))
    small_font = _font(font_path, int(cell * 0.145))
    draw.text(
        ((left + right) // 2, top + int(cell * 0.28)),
        "大富翁",
        fill="#2c3e50",
        font=title_font,
        anchor="mm",
    )
    round_text = f"第 {state.round_no} 回合"
    current = state.current_player
    if current is not None:
        round_text += f" · 轮到 {current.name}"
    draw.text(
        ((left + right) // 2, top + int(cell * 0.54)),
        round_text,
        fill="#555555",
        font=info_font,
        anchor="mm",
    )
    draw.text(
        ((left + right) // 2, top + int(cell * 0.72)),
        f"你可以：{next_actions(state)}。",
        fill="#b9770e",
        font=small_font,
        anchor="mm",
    )
    y = top + int(cell * 0.90)
    half = int(cell * 0.055)
    shown = state.players[:8]
    for index, player in enumerate(shown):
        color = PLAYER_COLORS[index % len(PLAYER_COLORS)]
        if player.bankrupt:
            text = f"{player.name}：破产"
        else:
            item = tile(player.position)
            text = f"{player.name} {player.cash} · {item.name}({player.position})"
        draw.ellipse(
            (left + int(cell * 0.35), y - half, left + int(cell * 0.35) + half * 2, y + half),
            fill=color,
        )
        draw.text(
            (left + int(cell * 0.52), y),
            text,
            fill="#333333",
            font=small_font,
            anchor="lm",
        )
        y += int(cell * 0.25)
    if len(state.players) > 8:
        draw.ellipse(
            (left + int(cell * 0.35), y - half, left + int(cell * 0.35) + half * 2, y + half),
            fill="#7f8c8d",
        )
        draw.text(
            (left + int(cell * 0.52), y),
            f"等 {len(state.players) - 8} 人",
            fill="#555555",
            font=small_font,
            anchor="lm",
        )
        y += int(cell * 0.25)
    if state.phase == PHASE_FINISHED and state.winner:
        draw.text(
            ((left + right) // 2, y + int(cell * 0.10)),
            f"获胜：{state.winner}",
            fill="#c0392b",
            font=info_font,
            anchor="mm",
        )

    legend_y = top + int(cell * 3.4)
    help_font = _font(font_path, int(cell * 0.128))
    sub_font = _font(font_path, int(cell * 0.110))
    draw.text(
        ((left + right) // 2, legend_y),
        "帮助：",
        fill="#666666",
        font=info_font,
        anchor="mm",
    )
    row_y = legend_y + int(cell * 0.19)
    row_step = int(cell * 0.16)
    center_x = (left + right) // 2
    left_x = center_x - int(cell * 1.9)
    right_x = center_x + int(cell * 0.3)
    for slot, (command, description) in enumerate(HELP_ITEMS[:8]):
        draw.text(
            (left_x, row_y + slot * row_step),
            f"{command}：{description}",
            fill="#333333",
            font=help_font,
            anchor="lm",
        )
    for slot, (command, description) in enumerate(HELP_ITEMS[8:]):
        draw.text(
            (right_x, row_y + slot * row_step),
            f"{command}：{description}",
            fill="#333333",
            font=help_font,
            anchor="lm",
        )
    note_y = row_y + 8 * row_step + int(cell * 0.06)
    for note in HELP_NOTES:
        draw.text(
            (center_x, note_y),
            note,
            fill="#777777",
            font=sub_font,
            anchor="mm",
        )
        note_y += int(cell * 0.12)

    draw.text(
        ((left + right) // 2, bottom - int(cell * 0.36)),
        "按编号行进 · 27 后回到 0（起点）",
        fill="#666666",
        font=small_font,
        anchor="mm",
    )
    draw.text(
        ((left + right) // 2, bottom - int(cell * 0.20)),
        "经过起点 +200 · 输入「帮」查看指令",
        fill="#888888",
        font=small_font,
        anchor="mm",
    )


def render_board_png(
    state: GameState, font_path: str = "", palette_colors: int = 256
) -> bytes:
    found = find_font(font_path)
    if found is None:
        raise RuntimeError("找不到可用的中文字体，请配置 board_font")
    cell = CELL
    size = cell * GRID
    image = Image.new("RGB", (size, size), "#f7f4ec")
    draw = ImageDraw.Draw(image)
    name_font = _font(found, int(cell * 0.125))
    small_font = _font(found, int(cell * 0.095))
    tiny_font = _font(found, int(cell * 0.065))
    bar_font = _font(found, int(cell * 0.062))
    current = (
        state.current_player if state.phase == PHASE_PLAYING else None
    )
    highlight_index = current.position if current is not None else -1

    for item in BOARD:
        col, row = _cell_xy(item.index)
        x0 = col * cell
        y0 = row * cell
        x1 = x0 + cell
        y1 = y0 + cell
        is_current = item.index == highlight_index
        fill = board_fill(item)
        if is_current:
            fill = _blend(fill, "#ffe58a", 0.55)
        draw.rectangle((x0, y0, x1, y1), fill=fill, outline="#8a8a8a", width=3)
        if is_current:
            draw.rectangle((x0 + 1, y0 + 1, x1 - 1, y1 - 1), outline="#8a6d00", width=2)
            draw.rectangle((x0 + 3, y0 + 3, x1 - 3, y1 - 3), outline="#f1c40f", width=8)
            draw.rectangle((x0 + 3, y0 + 3, x1 - 3, y0 + 22), fill="#f1c40f")
            draw.text(
                ((x0 + x1) // 2, y0 + 12),
                "轮到",
                fill="#5b4200",
                font=bar_font,
                anchor="mm",
            )
        elif item.kind == "property":
            draw.rectangle(
                (x0 + 3, y0 + 3, x1 - 3, y0 + 22),
                fill=GROUP_COLORS.get(item.group, "#999999"),
            )
        elif item.kind == "railroad":
            draw.rectangle((x0 + 3, y0 + 3, x1 - 3, y0 + 22), fill="#55606b")
        elif item.kind == "utility":
            draw.rectangle((x0 + 3, y0 + 3, x1 - 3, y0 + 22), fill="#6b7f8a")

        if item.kind in ("property", "railroad", "utility"):
            deed = state.deeds.get(item.index)
            if deed is not None and deed.owner:
                owner_index = next(
                    (
                        i
                        for i, player in enumerate(state.players)
                        if player.name == deed.owner
                    ),
                    0,
                )
                color = PLAYER_COLORS[owner_index % len(PLAYER_COLORS)]
                if not is_current:
                    draw.rectangle(
                        (x0 + 3, y0 + 3, x1 - 3, y1 - 3), outline=color, width=8
                    )
                draw.text(
                    (x1 - 14, y0 + 34),
                    _short_name(deed.owner),
                    fill=color,
                    font=small_font,
                    anchor="ra",
                )
            if deed is not None and deed.houses:
                count = 5 if deed.houses >= 5 else deed.houses
                hx = x1 - 30
                for slot in range(count):
                    hy = y1 - 30 - slot * 22
                    draw.rectangle(
                        (hx, hy, hx + 16, hy + 16),
                        fill="#1a7f37" if deed.houses < 5 else "#b03a2e",
                    )
            if deed is not None and deed.mortgaged:
                draw.text(
                    ((x0 + x1) // 2, y1 - int(cell * 0.23)),
                    "抵押",
                    fill="#b03a2e",
                    font=tiny_font,
                    anchor="mm",
                )

        lines = _wrap(item.name, 7)
        text_y = y0 + int(cell * 0.38)
        for line in lines:
            draw.text(
                ((x0 + x1) // 2, text_y),
                line,
                fill="#1c1c1c",
                font=name_font,
                anchor="mm",
            )
            text_y += int(cell * 0.13)
        if item.price:
            draw.text(
                ((x0 + x1) // 2, y1 - int(cell * 0.105)),
                str(item.price),
                fill="#444444",
                font=small_font,
                anchor="mm",
            )
        draw.text(
            (x0 + 18, y0 + 26),
            str(item.index),
            fill="#777777",
            font=tiny_font,
            anchor="la",
        )
        if is_current:
            _draw_pin(draw, cell, x0, y0)

    _draw_flow_arrows(draw, cell)
    _draw_occupants(draw, state, cell, found)
    _draw_center(draw, state, found, cell)
    buffer = io.BytesIO()
    if palette_colors:
        image = image.quantize(
            colors=palette_colors,
            method=Image.Quantize.MEDIANCUT,
            dither=Image.Dither.NONE,
        )
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def _wrap(text: str, width: int) -> list[str]:
    if len(text) <= width:
        return [text]
    return [text[i:i + width] for i in range(0, len(text), width)]


def board_caption(state: GameState) -> str:
    if state.phase == PHASE_FINISHED:
        return (
            f"大富翁棋盘（对局结束，获胜者：{state.winner or '无'}）"
            "｜输入「开始大富翁」再来一局"
        )
    current = state.current_player
    base = f"大富翁棋盘（第 {state.round_no} 回合）"
    if current is None:
        return f"{base}｜你可以：{next_actions(state)}。"
    return f"{base}｜[@{current.name}] 你可以：{next_actions(state)}。"
