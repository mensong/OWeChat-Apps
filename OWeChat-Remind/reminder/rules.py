# -*- coding: utf-8 -*-
"""网关侧匹配规则：由机器人名生成 hello 上报的默认规则。"""

from __future__ import annotations

import re
import unicodedata

KEYWORD = "提醒我"
LIST_KEYWORD = "我的提醒"


def _char_spaced(text: str) -> str:
    """字间允许任意空白，与 OfferHandler 的入口判断保持一致。"""

    return r"\s*".join(re.escape(ch) for ch in text)


def build_rules(bot_name: str) -> list[dict]:
    """生成默认规则：同时包含 @机器人名 和「提醒我」或「我的提醒」，顺序不限。

    网关按原始内容做 re.search 且不做全角归一化，这里用 [@＠] 和字间 \\s*
    覆盖 OCR 常见变形，保持与 OfferHandler 的入口条件一致。
    """

    bot = _char_spaced(unicodedata.normalize("NFKC", bot_name))
    keyword = _char_spaced(KEYWORD)
    list_keyword = _char_spaced(LIST_KEYWORD)
    pattern = (
        rf"(?s)(?=.*[@＠]\s*{bot})"
        rf"(?:(?=.*{keyword})|(?=.*{list_keyword}))"
    )
    return [{"regex": pattern}]
