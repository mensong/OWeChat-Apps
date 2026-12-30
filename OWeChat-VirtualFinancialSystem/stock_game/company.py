"""虚拟公司纯计算：每小时独立经营盈亏与市值。"""
from __future__ import annotations

import hashlib
import random

UNIT_RANGE_COINS = 75
OPERATION_COST_COINS = 10
PERIODS_PER_DAY = 24


def _seed(*parts) -> int:
    raw = "|".join(str(p) for p in parts).encode("utf-8")
    return int.from_bytes(hashlib.sha256(raw).digest()[:8], "big")


def _unit_hourly_profit(chat_key: str, code: str, period: str) -> int:
    """原始小时因子，范围 -75～+75，均值为 0。"""
    rng = random.Random(_seed("company", chat_key, code, period))
    base = rng.randint(-20, 40)
    industry_bonus = rng.randint(-15, 15)
    event = rng.randint(-30, 30)
    return base + industry_bonus + event - OPERATION_COST_COINS


def _scale_cents(unit: int, capital_cents: int, percent: int) -> int:
    """把 -75～75 的因子缩放为 capital × percent% 的小时盈亏（分）。"""
    numerator = unit * int(capital_cents) * int(percent)
    denominator = UNIT_RANGE_COINS * 100
    if numerator >= 0:
        return (numerator + denominator // 2) // denominator
    return -((-numerator + denominator // 2) // denominator)


def hourly_profit_cents(chat_key: str, code: str, period: str,
                        capital_cents: int, percent: int = 5) -> int:
    """单个小时的盈亏（分）。10000 金币本金、5% 时约在 ±500 金币。"""
    return _scale_cents(
        _unit_hourly_profit(chat_key, code, period),
        int(capital_cents), int(percent))


def daily_profit_cents(chat_key: str, code: str, date: str,
                       capital_cents: int, percent: int = 5) -> int:
    """当天 24 个独立小时之和，供统计与测试使用。"""
    return sum(
        hourly_profit_cents(
            chat_key, code, f"{date}-{hour:02d}", capital_cents, percent)
        for hour in range(PERIODS_PER_DAY))


def market_cap_cents(price_cents: int, total_shares: int) -> int:
    return int(price_cents) * int(total_shares)


def dividend_share_cents(total_dividend_cents: int, shares: int,
                         total_shares: int) -> int:
    if total_shares <= 0 or total_dividend_cents <= 0:
        return 0
    return total_dividend_cents * int(shares) // int(total_shares)
