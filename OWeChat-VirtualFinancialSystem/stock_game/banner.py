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

_UNICODE_SAMPLE = "█╗╔═║─·–¥"


def display_width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
               for ch in text)


_LETTERS = {
    "S": ("███████╗", "██╔════╝", "███████╗", "╚════██║", "███████║", "╚══════╝"),
    "T": ("████████╗", "╚══██╔══╝", "   ██║   ", "   ██║   ", "   ██║   ", "   ╚═╝   "),
    "O": (" ██████╗ ", "██╔═══██╗", "██║   ██║", "██║   ██║", "╚██████╔╝", " ╚═════╝ "),
    "C": (" ██████╗ ", "██╔════╝ ", "██║      ", "██║      ", "╚██████╗ ", " ╚═════╝ "),
    "K": ("██╗  ██╗", "██║ ██╔╝", "█████╔╝ ", "██╔═██╗ ", "██║  ██╗", "╚═╝  ╚═╝"),
}

LOGO = tuple(
    " ".join(_LETTERS[ch][row] for ch in "STOCK").rstrip()
    for row in range(6)
)
WIDTH = 73
LABEL_WIDTH = 8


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
        row("S T O C K   G A M E"),
        row(f"WeChat stock game    v{__version__}"),
        blank,
        edge,
    )


def _num(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else f"{value:g}"


def _rows(
    config: AppConfig, config_path: str, universe_count: int,
    zh: bool, unicode_ok: bool,
) -> list[tuple[str, str]]:
    sep = " · " if unicode_ok else " | "
    dash = "–" if unicode_ok else "-"
    tick = f"{_num(config.tick_seconds)}s"
    capital = (
        f"{config.company_min_capital_coins}{dash}"
        f"{config.company_max_capital_coins}")
    if zh:
        return [
            ("配置", str(config_path)),
            ("网关", config.gateway_url),
            ("app_id", config.app_id),
            ("数据库", config.database_url),
            ("行情", f"tick {tick}{sep}结算 每小时"),
            ("资金", f"注册 {capital}{sep}启动 {config.welcome_coins}"),
            ("股票池", f"{universe_count} 支{sep}{config.universe_path}"),
        ]
    return [
        ("config", str(config_path)),
        ("gateway", config.gateway_url),
        ("app_id", config.app_id),
        ("database", config.database_url),
        ("market", f"tick {tick}{sep}settle hourly"),
        ("capital", f"register {capital}{sep}welcome {config.welcome_coins}"),
        ("universe", f"{universe_count} stocks{sep}{config.universe_path}"),
    ]


def build_banner(
    config: AppConfig,
    config_path: str,
    universe_count: int,
    *,
    color: bool = False,
    unicode_ok: bool = True,
    cjk_ok: bool = True,
) -> list[str]:
    gold = (lambda text: f"{GOLD}{text}{RESET}") if color else (lambda text: text)
    dim = (lambda text: f"{DIM}{text}{RESET}") if color else (lambda text: text)

    logo = LOGO if unicode_ok else _ascii_logo()
    lines: list[str] = []
    for line in logo:
        padding = max(0, (WIDTH - display_width(line)) // 2)
        lines.append(gold(" " * padding + line))
    dot = "·" if unicode_ok else "|"
    if cjk_ok:
        subtitle = f"微信群模拟炒股 {dot} STOCK GAME  v{__version__}"
    else:
        subtitle = f"STOCK GAME  v{__version__}"
    indent = max(0, (WIDTH - display_width(subtitle)) // 2)
    lines.append(" " * indent + gold(subtitle))
    lines.append("")

    rows = _rows(config, config_path, universe_count, cjk_ok, unicode_ok)
    rule_width = max([WIDTH] + [LABEL_WIDTH + 2 + display_width(value)
                                for _, value in rows])
    rule = "─" if unicode_ok else "-"
    lines.append(dim(rule * rule_width))
    for label, value in rows:
        padding = " " * max(0, LABEL_WIDTH - display_width(label))
        lines.append("  " + dim(label + padding) + value)
    lines.append(dim(rule * rule_width))
    lines.append("  " + dim("正在连接网关…" if cjk_ok
                             else "connecting to gateway..."))
    return lines


class StartupBanner:
    def __init__(self, stream: TextIO, config: AppConfig, config_path: str,
                 universe_count: int) -> None:
        self.stream = stream
        self.config = config
        self.config_path = config_path
        self.universe_count = universe_count
        self.color = _color_enabled(stream)
        self.unicode_ok = _encodable(stream, _UNICODE_SAMPLE)
        self.cjk_ok = _encodable(stream, "微信群模拟炒股")

    def show(self) -> None:
        for line in build_banner(
            self.config,
            self.config_path,
            self.universe_count,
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
            text = f"connected: chat={chat or 'unknown'}, " \
                   f"wechat online={online_text}"
        prefix = GOLD if self.color else ""
        suffix = RESET if self.color else ""
        print("  " + prefix + text + suffix, file=self.stream)
        self.stream.flush()
