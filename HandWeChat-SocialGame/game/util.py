"""通用工具：时钟、时间格式化、数值格式化、文本与群标题规范化。"""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Callable

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None

TRAILING_PUNCT = "。！？!?，,、~～…"


def make_clock(tz_name: str) -> Callable[[], datetime]:
    tz = None
    if ZoneInfo is not None:
        try:
            tz = ZoneInfo(tz_name)
        except Exception:
            tz = None
    if tz is None:
        tz = timezone(timedelta(hours=8))

    def now() -> datetime:
        return datetime.now(tz)

    now.tz = tz
    return now


def fmt_iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def parse_iso(s: str) -> datetime:
    return datetime.fromisoformat(s)


_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def parse_hhmm(value: str, allow_end_of_day: bool = False) -> int | None:
    """HH:MM → 当天第几分钟；allow_end_of_day 时接受 24:00（返回 1440）。"""
    if isinstance(value, str) and allow_end_of_day and value == "24:00":
        return 24 * 60
    if not isinstance(value, str):
        return None
    m = _HHMM_RE.match(value)
    if m is None:
        return None
    return int(m.group(1)) * 60 + int(m.group(2))


def in_time_window(now: datetime, start: str, end: str) -> bool:
    """[start, end) 内为真；start > end 表示跨午夜，start == end 表示全天。"""
    s = parse_hhmm(start)
    e = parse_hhmm(end, allow_end_of_day=True)
    if s is None or e is None or s == e:
        return True
    minute = now.hour * 60 + now.minute
    if s < e:
        return s <= minute < e
    return minute >= s or minute < e


def _quantize(x, pattern: str) -> Decimal:
    return Decimal(str(x)).quantize(Decimal(pattern), rounding=ROUND_HALF_UP)


def round2(x) -> float:
    return float(_quantize(x, "0.01"))


def fmt_charm(x) -> str:
    return str(_quantize(x, "0.1"))


def scale_coins(raw: int, coeff: float, cap: int = 0) -> int:
    """按系数缩放金币收益；正负同缩放、方向不翻转（至少 ±1），0 保持 0。

    cap > 0 时按绝对值封顶（正负都受限）。
    """
    if raw == 0:
        return 0
    value = int(round(raw * coeff))
    value = max(1, value) if raw > 0 else min(-1, value)
    if cap > 0:
        value = max(-cap, min(cap, value))
    return value


def normalize_text(text: str | None, allow_hash: bool = True) -> str:
    if text is None:
        return ""
    t = unicodedata.normalize("NFKC", text)
    t = re.sub(r"\s+", " ", t).strip()
    if allow_hash and t.startswith("#"):
        t = t[1:].lstrip()
    t = t.rstrip(TRAILING_PUNCT).strip()
    return t


def compact_text(text: str | None) -> str:
    """自动回复规则匹配用文本：NFKC 规范化后删除全部空白。

    OCR 会在字间、昵称内插入空格，规则正则不必再写 \\s*。
    """
    if text is None:
        return ""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))


def normalize_title(title: str | None) -> str:
    """群标题规范化：NFKC、去掉全部空白（OCR 空格噪声）、去掉尾部成员数。

    例：`888 种田大队 (71)` / `888种田大队（71人）` 都规范化为 `888种田大队`。
    """
    if not title:
        return ""
    t = unicodedata.normalize("NFKC", title)
    t = re.sub(r"\s+", "", t)
    t = re.sub(r"[\(（]\d+人?[\)）]$", "", t)
    return t
