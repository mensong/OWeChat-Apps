# -*- coding: utf-8 -*-
"""启动画面：字符画 LOGO 与运行参数。"""

from __future__ import annotations

import logging
import os
import sys
import unicodedata
from pathlib import Path

from .app import DEFAULT_COMMAND, DEFAULT_URL, command_regex

log = logging.getLogger(__name__)

LOGO = r"""
 ___ __  __    _    ____ _____
|_ _|  \/  |  / \  / ___| ____|
 | || |\/| | / _ \| |  _|  _|
 | || |  | |/ ___ \ |_| | |___
|___|_|  |_/_/   \_\____|_____|
""".strip("\n")

TITLE = "HandWeChat · 看图"
LABEL_WIDTH = 8

_RESET = "\x1b[0m"
_BOLD = "\x1b[1m"
_DIM = "\x1b[2m"
_CYAN = "\x1b[36m"
_YELLOW = "\x1b[33m"


def _display_width(text: str) -> int:
    return sum(
        2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
        for ch in text
    )


def _pad(text: str, width: int) -> str:
    return text + " " * max(width - _display_width(text), 0)


def _center(text: str, width: int) -> str:
    return " " * (max(width - _display_width(text), 0) // 2) + text


def _card_entries(
    config: dict, image_count: int | None
) -> list[tuple[str, str]]:
    bot_names = [name for name in config.get("bot_names") or [] if name]
    command = config.get("command") or DEFAULT_COMMAND
    command_text = " ".join(f"@{name}" for name in bot_names) or "@未配置"

    image_dir = config.get("image_dir")
    if not image_dir:
        image_text = "未配置"
    elif image_count is None:
        image_text = str(image_dir)
    else:
        image_text = f"{image_dir}（{image_count} 张）"

    return [
        ("app_id", str(config.get("app_id") or "未配置")),
        ("网关", str(config.get("url") or DEFAULT_URL)),
        ("机器人", "、".join(bot_names) or "未配置"),
        ("命令", f"{command_text} {command}"),
        ("图片", image_text),
        ("日志", str(config.get("log_path") or "仅控制台")),
        ("粗筛", command_regex(command)),
    ]


def _compose(config: dict, image_count: int | None, color: bool) -> str:
    width = max(_display_width(line) for line in LOGO.splitlines())
    lines: list[str] = []

    for line in LOGO.splitlines():
        lines.append(f"{_BOLD}{_CYAN}{line}{_RESET}" if color else line)
    title = _center(TITLE, width)
    lines.append(f"{_BOLD}{_YELLOW}{title}{_RESET}" if color else title)
    lines.append("")

    for label, value in _card_entries(config, image_count):
        padded = _pad(label, LABEL_WIDTH)
        if color:
            lines.append(f"  {_DIM}{padded}{_RESET}{value}")
        else:
            lines.append(f"  {padded}{value}")

    lines.append("")
    return "\n".join(lines) + "\n"


def render_banner(config: dict, image_count: int | None = None) -> str:
    """渲染无色启动画面，用于日志落盘与测试。"""
    return _compose(config, image_count, color=False)


def print_banner(
    config: dict, image_count: int | None = None, stream=None
) -> None:
    """输出启动画面：TTY 下带颜色，日志文件始终写无色版本。"""
    stream = sys.stdout if stream is None else stream
    _write(_compose(config, image_count, _color_enabled(stream)), stream)
    _append_log(config, render_banner(config, image_count))


def _color_enabled(stream) -> bool:
    if os.environ.get("NO_COLOR"):
        return False
    if not getattr(stream, "isatty", lambda: False)():
        return False
    return _enable_windows_vt(stream)


def _enable_windows_vt(stream) -> bool:
    """Windows 控制台默认不解析 ANSI，尝试打开 VT 处理，失败则退回纯文本。"""
    if not sys.platform.startswith("win"):
        return True
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-12 if stream is sys.stderr else -11)
        mode = ctypes.c_uint32()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        return bool(kernel32.SetConsoleMode(handle, mode.value | 0x0004))
    except (AttributeError, OSError, ValueError):
        return False


def _write(text: str, stream) -> None:
    try:
        stream.write(text)
    except UnicodeEncodeError:
        encoding = getattr(stream, "encoding", None) or "utf-8"
        safe = text.encode(encoding, "replace").decode(encoding, "replace")
        stream.write(safe)
    flush = getattr(stream, "flush", None)
    if flush is not None:
        flush()


def _append_log(config: dict, text: str) -> None:
    log_path = config.get("log_path")
    if not log_path:
        return
    path = Path(log_path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(text)
    except OSError:
        log.warning("启动画面写入日志失败：%s", path)
