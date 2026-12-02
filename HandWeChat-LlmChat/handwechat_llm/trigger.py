# -*- coding: utf-8 -*-
"""@机器人 提及识别与清理。"""

from __future__ import annotations

import re

_ZERO_WIDTH = "​‌‍‎‏⁠﻿"
_HORIZONTAL_SPACE = " \t　 " + _ZERO_WIDTH
_AT_CHARS = "@＠"


def find_bot_mention(content: str, names: tuple[str, ...]) -> tuple[bool, str]:
    """判断内容是否 @ 了机器人，并返回去掉提及后的正文。

    支持全角 @、@ 与名字之间的空格、不间断空格和零宽字符；
    多个别名按最长优先匹配。
    """

    text = content or ""
    if not text or not names:
        return False, text.strip()

    pattern = _mention_pattern(names)
    if pattern.search(text) is None:
        return False, text.strip()

    cleaned = pattern.sub(" ", text)
    cleaned = re.sub(rf"[{_HORIZONTAL_SPACE}]{{2,}}", " ", cleaned)
    return True, cleaned.strip()


def _mention_pattern(names: tuple[str, ...]) -> re.Pattern[str]:
    ordered = sorted(names, key=len, reverse=True)
    alternatives = "|".join(re.escape(name) for name in ordered)
    return re.compile(rf"[{_AT_CHARS}][\s{_ZERO_WIDTH}]*({alternatives})")
