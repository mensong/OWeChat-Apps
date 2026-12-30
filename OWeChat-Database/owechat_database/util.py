"""时间、规范化与数值工具。"""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP


def fmt_iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def parse_iso(s: str) -> datetime:
    return datetime.fromisoformat(s)


def round2(x) -> float:
    return float(Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def normalize_title(title: str | None) -> str:
    """群标题规范化：NFKC、去掉全部空白、去掉尾部成员数。

    与 WeChatBot 的 game.util.normalize_title 保持一致。
    """
    if not title or not isinstance(title, str):
        return ""
    t = unicodedata.normalize("NFKC", title)
    t = re.sub(r"\s+", "", t)
    t = re.sub(r"[\(（]\d+人?[\)）]$", "", t)
    return t


def normalize_name(name: str | None) -> str:
    """昵称只做首尾空白清理，保持与现有 OCR 结果一致。"""
    if not name or not isinstance(name, str):
        return ""
    return name.strip()


def normalize_group_or_name(value: str | None) -> str:
    return normalize_title(value)
