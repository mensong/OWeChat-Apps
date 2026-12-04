# -*- coding: utf-8 -*-
"""启动横幅：字符画 LOGO 和启动信息。"""

from __future__ import annotations

from datetime import datetime
import sys
from typing import TextIO
import unicodedata

from . import __version__
from .config import AppConfig

_LOGO_UNICODE = """
██╗  ██╗██╗    ██╗ ██████╗
██║  ██║██║    ██║██╔════╝
███████║██║ █╗ ██║██║
██╔══██║██║███╗██║██║
██║  ██║╚███╔███╔╝╚██████╗
╚═╝  ╚═╝ ╚══╝╚══╝  ╚═════╝

██╗     ██╗     ███╗   ███╗
██║     ██║     ████╗ ████║
██║     ██║     ██╔████╔██║
██║     ██║     ██║╚██╔╝██║
███████╗███████╗██║ ╚═╝ ██║
╚══════╝╚══════╝╚═╝     ╚═╝
""".strip("\n")

_LOGO_ASCII = """
 _   _ __        __  ____
| | | |\\ \\      / / / ___|
| |_| | \\ \\ /\\ / / | |
|  _  |  \\ V  V /  | |___
|_| |_|   \\_/\\_/    \\____|

 _      _      __  __
| |    | |    |  \\/  |
| |    | |    | |\\/| |
| |___ | |___ | |  | |
|_____||_____||_|  |_|
""".strip("\n")

_LABEL_WIDTH = 9
_INDENT = " " * (2 + _LABEL_WIDTH)


def _display_width(text: str) -> int:
    return sum(
        2 if unicodedata.east_asian_width(char) in "WF" else 1
        for char in text
    )


def _field(label: str, value: str) -> str:
    padding = max(1, _LABEL_WIDTH - _display_width(label))
    return f"  {label}{' ' * padding}{value}"


def render_banner(config: AppConfig, *, ascii_logo: bool = False) -> str:
    logo = _LOGO_ASCII if ascii_logo else _LOGO_UNICODE
    names = " / ".join(f"@{name}" for name in config.bot.names)
    rules = config.gateway.rules
    rule_text = "全部匹配" if not rules else f"{len(rules)} 条"
    key_text = "已配置" if config.llm.api_key else "未配置"
    memory = config.memory
    if memory.enabled:
        memory_text = (
            f"{memory.base_url} · 上下文 {memory.max_messages} 条"
            f" / {memory.max_chars} 字"
        )
        memory_detail = f"调用方 app_id={config.gateway.app_id}"
    else:
        memory_text = "未启用"
        memory_detail = "只带当前消息，无历史上下文"

    lines = [
        "",
        logo,
        "",
        f"  HandWeChat-LLM  ·  微信 @机器人 · 大模型助手  v{__version__}",
        "",
        _field("版本", f"v{__version__}"),
        _field("网关", config.gateway.url),
        _INDENT + f"app_id={config.gateway.app_id}",
        _field("规则", rule_text),
        _field("机器人", names),
        _field("模型", config.llm.endpoint),
        _INDENT + f"model={config.llm.model} · key={key_text}",
        _field("记忆", memory_text),
        _INDENT + memory_detail,
        _field(
            "日志",
            f"{config.logging.file}（{config.logging.level}）"
            f" · {config.logging.dir}",
        ),
        _field("启动", datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
        "",
    ]
    return "\n".join(lines)


def print_banner(config: AppConfig, stream: TextIO | None = None) -> None:
    stream = sys.stdout if stream is None else stream
    text = render_banner(config)
    encoding = getattr(stream, "encoding", None)
    if encoding:
        try:
            text.encode(encoding)
        except (UnicodeEncodeError, LookupError):
            text = render_banner(config, ascii_logo=True)
            try:
                text.encode(encoding)
            except (UnicodeEncodeError, LookupError):
                text = text.encode(encoding, "replace").decode(
                    encoding, "replace"
                )
    stream.write(text + "\n")
    stream.flush()
