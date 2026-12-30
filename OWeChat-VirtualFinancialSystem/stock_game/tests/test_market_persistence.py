"""行情快照落盘与恢复测试。"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from stock_game.market import MarketEngine
from stock_game.universe import Stock, Universe

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone(timedelta(hours=8)))


def make_universe(count: int = 3) -> Universe:
    industries = ["科技", "银行"]
    stocks = [
        Stock(
            code=f"M{index:03d}",
            name=f"测试{index}",
            industry=industries[index % len(industries)],
            base_price_cents=500 + index * 37,
            volatility=0.002,
            beta=1.0,
            gamma=1.0,
            shares=100000 * (index + 1),
        )
        for index in range(count)
    ]
    return Universe(stocks, industries)


def test_save_and_restore_roundtrip(tmp_path):
    universe = make_universe()
    left = MarketEngine(universe)
    for _ in range(20):
        left.tick("群", NOW)
    left.set_company_price("群", "C001", 123, NOW)
    path = tmp_path / "market.json"
    left.save_state(path)

    right = MarketEngine(universe)
    assert right.load_state(path) is True
    assert right.snapshot("群") == left.snapshot("群")
    restored = right.ensure_chat("群")
    original = left.ensure_chat("群")
    assert restored.tick_no == original.tick_no
    assert restored.day == original.day
    assert restored.index == original.index
    assert restored.day_open == original.day_open
    assert right.history_for("群", "M000") == left.history_for("群", "M000")

    left.tick("群", NOW)
    right.tick("群", NOW)
    assert right.snapshot("群") == left.snapshot("群")


def test_missing_state_file_returns_false(tmp_path):
    engine = MarketEngine(make_universe())
    assert engine.load_state(tmp_path / "missing.json") is False


def test_corrupt_state_raises(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text("{not json", encoding="utf-8")
    engine = MarketEngine(make_universe())
    with pytest.raises(ValueError):
        engine.load_state(path)


def test_day_rollover_after_restore(tmp_path):
    universe = make_universe()
    left = MarketEngine(universe)
    left.tick("群", NOW)
    before = left.snapshot("群")
    path = tmp_path / "market.json"
    left.save_state(path)

    right = MarketEngine(universe)
    right.load_state(path)
    right.tick("群", NOW + timedelta(days=1))
    market = right.ensure_chat("群")
    assert market.day == (NOW + timedelta(days=1)).date().isoformat()
    assert market.day_open == before


def test_state_keeps_one_day_of_history(tmp_path):
    engine = MarketEngine(make_universe(1))
    for _ in range(17400):
        engine.tick("群", NOW)
    path = tmp_path / "market.json"
    engine.save_state(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    history = data["markets"]["群"]["history"]["M000"]
    assert len(history) == 17280
    assert len(data["markets"]["群"]["index_history"]) == 17280


def test_state_file_is_valid_json(tmp_path):
    engine = MarketEngine(make_universe())
    for _ in range(5):
        engine.tick("群", NOW)
    path = tmp_path / "market.json"
    engine.save_state(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["version"] == 1
    assert "群" in data["markets"]
