"""公司经营公式测试。"""
from __future__ import annotations

from stock_game.company import (daily_profit_cents, dividend_share_cents,
                                market_cap_cents)


def test_daily_profit_is_deterministic():
    first = daily_profit_cents("群", "C0001", "2026-12-03")
    second = daily_profit_cents("群", "C0001", "2026-12-03")
    assert first == second
    assert daily_profit_cents("群", "C0001", "2026-12-04") != first


def test_daily_profit_range():
    values = [daily_profit_cents("群", f"C{i:04d}", "2026-12-03")
              for i in range(500)]
    assert min(values) >= -7500
    assert max(values) <= 7500
    for value in values:
        assert value % 100 == 0


def test_dividend_and_market_cap():
    assert dividend_share_cents(400, 600, 1000) == 240
    assert dividend_share_cents(400, 0, 1000) == 0
    assert dividend_share_cents(0, 600, 1000) == 0
    assert market_cap_cents(120, 1000) == 120000
