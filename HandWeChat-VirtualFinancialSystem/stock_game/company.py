"""虚拟公司纯计算：每日经营盈亏与市值。"""
from __future__ import annotations

import hashlib
import random

OPERATION_COST_COINS = 10


def _seed(*parts) -> int:
    raw = "|".join(str(p) for p in parts).encode("utf-8")
    return int.from_bytes(hashlib.sha256(raw).digest()[:8], "big")


def daily_profit_cents(chat_key: str, code: str, date: str,
                       industry: str = "综合") -> int:
    """profit = 基础经营 + 行业景气 + 随机事件 - 运营成本（金币，转成分）。"""
    rng = random.Random(_seed("company", chat_key, code, date, industry))
    base = rng.randint(-20, 40)
    industry_bonus = rng.randint(-15, 15)
    event = rng.randint(-30, 30)
    profit_coins = base + industry_bonus + event - OPERATION_COST_COINS
    return profit_coins * 100


def market_cap_cents(price_cents: int, total_shares: int) -> int:
    return int(price_cents) * int(total_shares)


def dividend_share_cents(total_dividend_cents: int, shares: int,
                         total_shares: int) -> int:
    if total_shares <= 0 or total_dividend_cents <= 0:
        return 0
    return total_dividend_cents * int(shares) // int(total_shares)
