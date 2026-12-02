# -*- coding: utf-8 -*-
"""启动横幅：字符画 LOGO、启动信息与连接状态。"""

from __future__ import annotations

import os
import unicodedata
from typing import TextIO

from . import __version__
from .config import AppConfig

GOLD = "\x1b[1;93m"
DIM = "\x1b[90m"
RESET = "\x1b[0m"

LOGO = (
    "███╗   ███╗ ██████╗ ███╗   ██╗ ██████╗ ██████╗  ██████╗ ██╗     ██╗   ██╗",
    "████╗ ████║██╔═══██╗████╗  ██║██╔═══██╗██╔══██╗██╔═══██╗██║     ╚██╗ ██╔╝",
    "██╔████╔██║██║   ██║██╔██╗ ██║██║   ██║██████╔╝██║   ██║██║      ╚████╔╝",
    "██║╚██╔╝██║██║   ██║██║╚██╗██║██║   ██║██╔═══╝ ██║   ██║██║       ╚██╔╝",
    "██║ ╚═╝ ██║╚██████╔╝██║ ╚████║╚██████╔╝██║     ╚██████╔╝███████╗    ██║",
    "╚═╝     ╚═╝ ╚═════╝ ╚═╝  ╚═══╝ ╚═════╝ ╚═╝      ╚═════╝ ╚══════╝    ╚═╝",
)

WIDTH = 73
LABEL_WIDTH = 8
_UNICODE_SAMPLE = "█╗╔═║─·–¥"


def display_width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)


def _encodable(stream: TextIO, text: str) -> bool:
    encoding = getattr(stream, "encoding", None) or "utf-8"
    try:
        text.encode(encoding)
    except (LookupError, UnicodeEncodeError):
        return False
    return True


def _color_enabled(stream: TextIO) -> bool:
    if os.environ.get("NO_COLOR"):
        return False
    if not getattr(stream, "isatty", lambda: False)():
        return False
    if os.name != "nt":
        return True
    return _enable_windows_ansi()


def _enable_windows_ansi() -> bool:
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        return bool(kernel32.SetConsoleMode(handle, mode.value | 0x0004))
    except (AttributeError, OSError):
        return False


def _ascii_logo() -> tuple[str, ...]:
    edge = "+" + "-" * (WIDTH - 2) + "+"
    blank = "|" + " " * (WIDTH - 2) + "|"

    def row(text: str) -> str:
        return "| " + text.ljust(WIDTH - 4) + " |"

    return (
        edge,
        blank,
        row("M O N O P O L Y"),
        row(f"WeChat group monopoly    v{__version__}"),
        blank,
        edge,
    )


def _num(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else f"{value:g}"


def _rows(
    config: AppConfig, config_path: str, zh: bool, unicode_ok: bool
) -> list[tuple[str, str]]:
    sep = " · " if unicode_ok else " | "
    dash = "–" if unicode_ok else "-"
    money = f"¥{config.start_money}" if unicode_ok else str(config.start_money)
    if config.max_rounds:
        rounds = str(config.max_rounds)
    else:
        rounds = "不限制" if zh else "none"
    hold = f"{_num(config.hold_seconds)}s"
    if config.turn_timeout_seconds:
        timeout = f"{_num(config.turn_timeout_seconds)}s"
    else:
        timeout = "关闭" if zh else "off"
    if zh:
        return [
            ("配置", str(config_path)),
            ("网关", config.gateway_url),
            ("app_id", config.app_id),
            (
                "人数",
                f"{config.min_players}{dash}{config.max_players} 人"
                f"{sep}起始资金 {money}",
            ),
            ("节奏", f"回合上限 {rounds}{sep}置顶 {hold}{sep}回合超时 {timeout}"),
            ("棋盘图", "开" if config.board_image else "关"),
        ]
    return [
        ("config", str(config_path)),
        ("gateway", config.gateway_url),
        ("app_id", config.app_id),
        (
            "players",
            f"{config.min_players}-{config.max_players}"
            f"{sep}start {config.start_money}",
        ),
        ("turn", f"rounds {rounds}{sep}pin {hold}{sep}timeout {timeout}"),
        ("board", "on" if config.board_image else "off"),
    ]


def build_banner(
    config: AppConfig,
    config_path: str,
    *,
    color: bool = False,
    unicode_ok: bool = True,
    cjk_ok: bool = True,
) -> list[str]:
    gold = (lambda text: f"{GOLD}{text}{RESET}") if color else (lambda text: text)
    dim = (lambda text: f"{DIM}{text}{RESET}") if color else (lambda text: text)

    lines = [gold(line) for line in (LOGO if unicode_ok else _ascii_logo())]
    dot = "·" if unicode_ok else "|"
    if cjk_ok:
        subtitle = f"微信群大富翁 {dot} WECHAT MONOPOLY  v{__version__}"
    else:
        subtitle = f"WECHAT MONOPOLY  v{__version__}"
    indent = max(0, (WIDTH - display_width(subtitle)) // 2)
    lines.append(" " * indent + gold(subtitle))
    lines.append("")

    rows = _rows(config, config_path, cjk_ok, unicode_ok)
    rule_width = max([WIDTH] + [LABEL_WIDTH + 2 + display_width(value) for _, value in rows])
    rule = "─" if unicode_ok else "-"
    lines.append(dim(rule * rule_width))
    for label, value in rows:
        padding = " " * max(0, LABEL_WIDTH - display_width(label))
        lines.append("  " + dim(label + padding) + value)
    lines.append(dim(rule * rule_width))
    lines.append("  " + dim("正在连接网关…" if cjk_ok else "connecting to gateway..."))
    return lines


class StartupBanner:
    def __init__(self, stream: TextIO, config: AppConfig, config_path: str) -> None:
        self.stream = stream
        self.config = config
        self.config_path = config_path
        self.color = _color_enabled(stream)
        self.unicode_ok = _encodable(stream, _UNICODE_SAMPLE)
        self.cjk_ok = _encodable(stream, "微信群大富翁")

    def show(self) -> None:
        for line in build_banner(
            self.config,
            self.config_path,
            color=self.color,
            unicode_ok=self.unicode_ok,
            cjk_ok=self.cjk_ok,
        ):
            print(line, file=self.stream)
        self.stream.flush()

    def connected(self, chat: str, online: bool | None) -> None:
        if self.cjk_ok:
            chat_text = chat or "未知"
            if online is None:
                online_text = "未知"
            else:
                online_text = "是" if online else "否"
            text = f"已连接：当前群={chat_text}，微信在线={online_text}"
        else:
            if online is None:
                online_text = "unknown"
            else:
                online_text = "yes" if online else "no"
            text = f"connected: chat={chat or 'unknown'}, wechat online={online_text}"
        prefix = GOLD if self.color else ""
        suffix = RESET if self.color else ""
        print("  " + prefix + text + suffix, file=self.stream)
        self.stream.flush()