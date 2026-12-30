# -*- coding: utf-8 -*-
"""触发时间表达式解析：一次性时间与 cron 表达式。"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from croniter import croniter
from dateutil import parser as date_parser

_RELATIVE_DAYS = (("今天", 0), ("明天", 1), ("后天", 2))
_EXPLICIT_DATE = re.compile(r"\d{4}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}")

_DURATION_UNITS = {
    "秒": 1,
    "秒钟": 1,
    "分": 60,
    "分钟": 60,
    "小时": 3600,
    "钟头": 3600,
    "天": 86400,
    "周": 604800,
    "星期": 604800,
    "礼拜": 604800,
}
_DURATION_SUFFIX = re.compile(r"\s*(?:以后|之后|后)$")
_DURATION_PART = re.compile(
    r"(\d{1,4})\s*个?\s*(秒钟|秒|分钟|分|小时|钟头|天|周|星期|礼拜)"
)
_HALF_DURATION = re.compile(r"^半\s*个?\s*(小时|钟头|天)$")
_CHINESE_CLOCK = re.compile(
    r"(?<![\d:])(\d{1,2})\s*[点时]\s*(?:(半)|整|(\d{1,2})\s*分?)?\s*钟?"
)


def make_cron(expr: str, start: datetime) -> croniter:
    """6 字段按「秒 分 时 日 月 周」解析，与文档一致；5 字段语义不变。"""

    return croniter(expr, start, second_at_beginning=len(expr.split()) == 6)


def is_cron(expr: str) -> bool:
    fields = expr.split()
    if len(fields) not in (5, 6):
        return False
    try:
        make_cron(expr, datetime.now())
    except (ValueError, KeyError):
        return False
    return True


def cron_min_interval(
    expr: str, now: datetime | None = None, iterations: int = 100
) -> timedelta:
    """扫描后续触发点，返回最小间隔；表达式无法产生触发点时抛异常。"""

    start = now or datetime.now()
    cron = make_cron(expr, start)
    prev = cron.get_next(datetime)
    min_gap = timedelta.max
    for _ in range(iterations):
        nxt = cron.get_next(datetime)
        gap = nxt - prev
        if gap < min_gap:
            min_gap = gap
        prev = nxt
    return min_gap


def parse_once(text: str) -> datetime | None:
    now = datetime.now()
    duration = _parse_duration(text, now)
    if duration is not None:
        return duration
    normalized = _replace_relative_day(text.strip(), now)
    normalized = _replace_chinese_clock(normalized)
    try:
        parsed = date_parser.parse(normalized, fuzzy=False)
    except (ValueError, OverflowError):
        return None
    if parsed >= now:
        return parsed
    if _EXPLICIT_DATE.search(normalized):
        return None
    while parsed < now:
        parsed += timedelta(days=1)
    return parsed


def advance_cron(expr: str, from_dt: datetime, now: datetime) -> datetime:
    """把 cron 的下次触发点推进到 now 之前最后一个周期点，避免停机后补发风暴。"""

    cron = make_cron(expr, from_dt)
    last = from_dt
    nxt = cron.get_next(datetime)
    while nxt <= now:
        last, nxt = nxt, cron.get_next(datetime)
    return last


def _parse_duration(text: str, now: datetime) -> datetime | None:
    """解析「6小时后」「30分钟之后」「7小时38分后」「半小时后」这类相对时长。"""

    value = text.strip()
    suffix = _DURATION_SUFFIX.search(value)
    if suffix is None:
        return None
    body = value[: suffix.start()].strip()

    half = _HALF_DURATION.fullmatch(body)
    if half is not None:
        seconds = _DURATION_UNITS[half.group(1)] // 2
    else:
        parts = _DURATION_PART.findall(body)
        if not parts or _DURATION_PART.sub("", body).strip():
            return None
        seconds = sum(
            int(amount) * _DURATION_UNITS[unit] for amount, unit in parts
        )
    if seconds <= 0:
        return None
    return now + timedelta(seconds=seconds)


def _replace_chinese_clock(text: str) -> str:
    """把「12点」「12点半」「12点30分」「12点整」写成 dateutil 能解析的 12:MM。"""

    def repl(match: re.Match[str]) -> str:
        hour = int(match.group(1))
        if match.group(2):
            minute = 30
        else:
            minute = int(match.group(3)) if match.group(3) else 0
        if hour > 23 or minute > 59:
            return match.group(0)
        return f"{hour}:{minute:02d}"

    return _CHINESE_CLOCK.sub(repl, text)


def _replace_relative_day(text: str, now: datetime) -> str:
    for prefix, offset in _RELATIVE_DAYS:
        if text.startswith(prefix):
            day = (now + timedelta(days=offset)).strftime("%Y-%m-%d")
            return f"{day} {text[len(prefix):].strip()}".strip()
    return text
