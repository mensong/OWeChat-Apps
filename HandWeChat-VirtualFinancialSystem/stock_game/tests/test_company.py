"""公司经营公式测试：按本金缩放的小时盈亏。"""
from __future__ import annotations

from stock_game.company import (PERIODS_PER_DAY, daily_profit_cents,
                                dividend_share_cents, hourly_profit_cents,
                                market_cap_cents)

CAPITAL_10000 = 10000 * 100
CAPITAL_500 = 500 * 100


def test_hourly_profit_is_deterministic():
    period = "2026-12-04-15"
    first = hourly_profit_cents(
        "群", "C001", period, CAPITAL_10000, 5)
    second = hourly_profit_cents(
        "群", "C001", period, CAPITAL_10000, 5)
    assert first == second
    assert hourly_profit_cents(
        "群", "C001", "2026-12-04-16", CAPITAL_10000, 5) != first


def test_hourly_profit_scales_with_capital():
    large = [hourly_profit_cents(
        "群", f"C{i:04d}", "2026-12-04-15", CAPITAL_10000, 5)
        for i in range(500)]
    assert min(large) >= -50000
    assert max(large) <= 50000

    small = [hourly_profit_cents(
        "群", f"C{i:04d}", "2026-12-04-15", CAPITAL_500, 5)
        for i in range(500)]
    assert min(small) >= -2500
    assert max(small) <= 2500


def test_daily_profit_is_sum_of_24_hours():
    date = "2026-12-04"
    daily = daily_profit_cents(
        "群", "C001", date, CAPITAL_10000, 5)
    hourly = [hourly_profit_cents(
        "群", "C001", f"{date}-{hour:02d}", CAPITAL_10000, 5)
        for hour in range(PERIODS_PER_DAY)]
    assert len(hourly) == 24
    assert sum(hourly) == daily


def test_dividend_and_market_cap():
    assert dividend_share_cents(400, 600, 1000) == 240
    assert dividend_share_cents(400, 0, 1000) == 0
    assert dividend_share_cents(0, 600, 1000) == 0
    assert market_cap_cents(120, 1000) == 120000
