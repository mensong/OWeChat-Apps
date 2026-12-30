# -*- coding: utf-8 -*-
"""撤回提示的 OCR 兼容解析。"""

from __future__ import annotations

import re

# 后缀：宽松匹配 OCR 可能的各种变体
# "撤回了一条消息" / "撤回了消息" / "撤回1条消息" / "撤回了一条 消息" / "撤回 一条消息"
RECALL_SUFFIX_RE = re.compile(
    r'撤回[\s　 ]*(?:了[\s　 ]*)?(?:一|1)?[\s　 ]*(?:条)?[\s　 ]*消息[\s　 ]*$'
)

# 只兼容四种引号：中文双引号 “” (U+201C/U+201D)、英文双引号 "" (U+0022)、
# 中文单引号 ‘’ (U+2018/U+2019)、英文单引号 '' (U+0027)
QUOTE_CHARS = '"\'“”‘’'

# strip 时一并清掉的空白（含 OCR 常见的零宽、全角空格）
BLANK_CHARS = ' \t　 ​﻿'


def parse_recall(content: str) -> str | None:
    """解析撤回提示，返回昵称；不是撤回提示则返回 None。"""

    if not content:
        return None
    text = content.strip(BLANK_CHARS)
    m = RECALL_SUFFIX_RE.search(text)
    if not m:
        return None
    nick = text[:m.start()].strip(QUOTE_CHARS + BLANK_CHARS)
    return nick or None
