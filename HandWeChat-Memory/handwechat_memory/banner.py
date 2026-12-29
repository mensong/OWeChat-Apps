# -*- coding: utf-8 -*-
"""启动横幅：字符画 LOGO、启动信息与服务就绪状态。"""

from __future__ import annotations

import os
import unicodedata
from typing import TextIO

from . import __version__
from .config import MemoryConfig

GOLD = "\x1b[1;93m"
DIM = "\x1b[90m"
RESET = "\x1b[0m"

LOGO = (
    "███╗   ███╗███████╗███╗   ███╗ ██████╗ ██████╗ ██╗   ██╗",
    "████╗ ████║██╔════╝████╗ ████║██╔═══██╗██╔══██╗╚██╗ ██╔╝",
    "██╔████╔██║█████╗  ██╔████╔██║██║   ██║██████╔╝ ╚████╔╝ ",
    "██║╚██╔╝██║██╔══╝  ██║╚██╔╝██║██║   ██║██╔══██╗  ╚██╔╝  ",
    "██║ ╚═╝ ██║███████╗██║ ╚═╝ ██║╚██████╔╝██║  ██║   ██║   ",
    "╚═╝     ╚═╝╚══════╝╚═╝     ╚═╝ ╚═════╝ ╚═╝  ╚═╝   ╚═╝   ",
)

WIDTH = 56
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
        row("M E M O R Y"),
        row(f"HandWeChat shared chat memory    v{__version__}"),
        blank,
        edge,
    )


def _rows(
    config: MemoryConfig, config_path: str, zh: bool, unicode_ok: bool
) -> list[tuple[str, str]]:
    sep = " · " if unicode_ok else " | "
    dash = "–" if unicode_ok else "-"
    listen = f"{config.host}:{config.port}"
    db = str(config.db_path)
    log_path = str(config.log_dir / config.log_file)
    app_count = len(config.apps)
    if zh:
        if app_count:
            apps = f"{app_count} 个"
        else:
            apps = f"0 个{sep}不校验 token"
        rows = [
            ("配置", str(config_path)),
            ("监听", listen),
            ("数据库", db),
            ("日志", log_path),
            ("应用", apps),
        ]
        if config.compression.enabled:
            rows.append(("压缩", "开"))
            rows.append(
                (
                    "摘要模型",
                    f"{config.llm.model}{sep}{config.llm.endpoint}"
                    f"{sep}key {'已配置' if config.llm.api_key else '未配置'}",
                )
            )
        else:
            rows.append(("压缩", "关"))
        return rows
    if app_count:
        apps = f"{app_count}"
    else:
        apps = f"0{sep}token not checked"
    rows = [
        ("config", str(config_path)),
        ("listen", listen),
        ("database", db),
        ("log", log_path),
        ("apps", apps),
    ]
    if config.compression.enabled:
        rows.append(("compress", "on"))
        rows.append(
            (
                "summary",
                f"{config.llm.model}{sep}{config.llm.endpoint}"
                f"{sep}key {'set' if config.llm.api_key else 'unset'}",
            )
        )
    else:
        rows.append(("compress", "off"))
    return rows


def build_banner(
    config: MemoryConfig,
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
        subtitle = (
            f"HandWeChat 共享聊天记忆服务 {dot} WECHAT MEMORY  v{__version__}"
        )
    else:
        subtitle = f"WECHAT MEMORY  v{__version__}"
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
    return lines


class StartupBanner:
    def __init__(
        self, stream: TextIO, config: MemoryConfig, config_path: str
    ) -> None:
        self.stream = stream
        self.config = config
        self.config_path = config_path
        self.color = _color_enabled(stream)
        self.unicode_ok = _encodable(stream, _UNICODE_SAMPLE)
        self.cjk_ok = _encodable(stream, "共享聊天记忆服务")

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

    def ready(self, url: str) -> None:
        if self.cjk_ok:
            text = f"已就绪：监听 {url}"
        else:
            text = f"ready: listening on {url}"
        prefix = GOLD if self.color else ""
        suffix = RESET if self.color else ""
        print("  " + prefix + text + suffix, file=self.stream)
        self.stream.flush()
