"""群名、昵称、时间与金额格式化工具。

normalize_title / normalize_name 必须与 handwechat_database.util 保持一致，
数据库仍会再做一次规范化。
"""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime


def normalize_title(title: str | None) -> str:
    if not title or not isinstance(title, str):
        return ""
    text = unicodedata.normalize("NFKC", title)
    text = re.sub(r"\s+", "", text)
    text = re.sub(r"[\(（]\d+人?[\)）]$", "", text)
    return text


def normalize_name(name: str | None) -> str:
    if not name or not isinstance(name, str):
        return ""
    return name.strip()


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def today() -> str:
    return datetime.now().astimezone().date().isoformat()


def current_period() -> str:
    return datetime.now().astimezone().strftime("%Y-%m-%d-%H")


def fmt_coins(cents: int) -> str:
    """把分金额格式化为金币字符串，整数省略小数位。"""
    cents = int(cents)
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    coins, rest = divmod(cents, 100)
    if rest:
        return f"{sign}{coins}.{rest:02d}"
    return f"{sign}{coins}"


def fmt_signed_pct(numerator: int, denominator: int) -> str:
    if denominator <= 0:
        return "0.00%"
    pct = numerator * 10000 / denominator
    return f"{pct:+.2f}%"
