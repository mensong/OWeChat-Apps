# -*- coding: utf-8 -*-
"""触发时间表达式解析：一次性时间与 cron 表达式。"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from croniter import croniter
from dateutil import parser as date_parser

_RELATIVE_DAYS = (("今天", 0), ("明天", 1), ("后天", 2))
_EXPLICIT_DATE = re.compile(r"\d{4}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}")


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
    normalized = _replace_relative_day(text.strip(), now)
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


def _replace_relative_day(text: str, now: datetime) -> str:
    for prefix, offset in _RELATIVE_DAYS:
        if text.startswith(prefix):
            day = (now + timedelta(days=offset)).strftime("%Y-%m-%d")
            return f"{day} {text[len(prefix):].strip()}".strip()
    return text
