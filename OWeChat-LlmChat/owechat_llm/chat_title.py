# -*- coding: utf-8 -*-
"""会话名归一化：去掉结尾的成员数括号。"""

from __future__ import annotations

import re

_TRAILING_COUNT = re.compile(r"\s*[（(]\s*[0-9０-９]+\s*[）)]\s*$")


def normalize_chat_title(title: str) -> str:
    """去掉结尾的「(数字)」括号段，可连续去掉多段。

    `测试群聊（2）`、`测试群聊 (2)`、`测试群聊 （2）` 都归一为 `测试群聊`。
    括号内容不是纯数字时保持不变；去掉后为空时回退到原值。
    """

    text = (title or "").strip()
    if not text:
        return ""

    normalized = text
    while True:
        stripped = _TRAILING_COUNT.sub("", normalized).strip()
        if stripped == normalized or not stripped:
            break
        normalized = stripped
    return normalized or text
