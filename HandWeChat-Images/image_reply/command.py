# -*- coding: utf-8 -*-
"""命令识别：@机器人名看图。"""

from __future__ import annotations

import re
from collections.abc import Sequence

_WHITESPACE_RE = re.compile(r"\s+")


def normalize(text: str) -> str:
    """去掉所有空白，并把全角 ＠ 归一成半角 @。"""

    return _WHITESPACE_RE.sub("", text or "").replace("＠", "@")


def is_command(content: str, bot_names: Sequence[str], command: str) -> bool:
    """内容去掉空白后必须严格等于 @昵称+命令。"""

    text = normalize(content)
    wanted = normalize(command)
    if not text or not wanted:
        return False
    return any(
        text == f"@{normalize(name)}{wanted}"
        for name in bot_names
        if normalize(name)
    )
