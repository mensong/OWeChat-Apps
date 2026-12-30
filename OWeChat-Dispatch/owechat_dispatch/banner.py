# -*- coding: utf-8 -*-
"""启动横幅：字符画 LOGO 与启动信息。"""

from __future__ import annotations

from datetime import datetime
import platform
import sys
import unicodedata

from . import __version__
from .config import DispatchConfig

LOGO = (
    " ____ ___ ____  ____   _  _____ ____ _   _\n"
    "|  _ \\_ _/ ___||  _ \\ / \\|_   _/ ___| | | |\n"
    "| | | | |\\___ \\| |_) / _ \\ | || |   | |_| |\n"
    "| |_| | | ___) |  __/ ___ \\| || |___|  _  |\n"
    "|____/___|____/|_| /_/   \\_\\_| \\____|_| |_|\n"
)

TAGLINE = "DISPATCH  ·  指令归一 / 派发  ·  gateway consumer"
INDENT = "  "


def _display_width(text: str) -> int:
    return sum(
        2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
        for ch in text
    )


def _llm_text(config: DispatchConfig) -> str:
    settings = config.llm
    if not settings.enabled:
        return "未启用"
    return "启用 · {} · {} 条指令".format(
        settings.model or "（未配置模型）",
        len(settings.commands),
    )


def _memory_text(config: DispatchConfig) -> str:
    settings = config.memory
    if not settings.enabled:
        return "未启用"
    return "启用 · {} · 上下文 {} 条".format(
        settings.base_url, settings.context_messages
    )


def render_startup(config: DispatchConfig) -> str:
    """把 LOGO 和当前配置的启动信息拼成一段文本，末尾带空行。"""

    normalizer = config.normalizer
    rows = [
        ("版本", __version__),
        ("配置文件", config.path),
        ("网关", config.gateway.url),
        ("应用 ID", config.gateway.app_id),
        ("重连间隔", f"{config.gateway.reconnect_seconds:g}s"),
        (
            "指令 / 别名",
            "{} / {}（regex {}）".format(
                normalizer.command_count,
                normalizer.configured_alias_count,
                normalizer.regex_alias_count,
            ),
        ),
        ("机器人名", "、".join(normalizer.mention.bot_names) or "（未配置）"),
        ("LLM 归一", _llm_text(config)),
        ("共享记忆", _memory_text(config)),
        ("Python", f"{platform.python_version()} · {sys.platform}"),
        ("启动时间", datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
    ]
    label_width = max(_display_width(label) for label, _ in rows)

    lines = [LOGO, INDENT + TAGLINE, ""]
    for label, value in rows:
        padding = " " * (label_width - _display_width(label) + 2)
        lines.append(f"{INDENT}{label}{padding}{value}")
    lines.append("")
    return "\n".join(lines)


def print_startup(config: DispatchConfig) -> None:
    """打印启动横幅；无输出流（如 pythonw 未重定向）时静默跳过。"""

    stream = sys.stdout
    if stream is None:
        return
    try:
        stream.write(render_startup(config) + "\n")
        stream.flush()
    except (OSError, ValueError):
        pass
