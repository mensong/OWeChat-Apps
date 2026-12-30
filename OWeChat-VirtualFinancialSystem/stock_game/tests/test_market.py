"""行情引擎可复现性与边界测试。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from stock_game.market import MarketEngine
from stock_game.universe import Stock, Universe

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone(timedelta(hours=8)))


def make_universe(count: int = 8) -> Universe:
    stocks = []
    industries = ["科技", "银行", "消费", "能源"]
    for index in range(count):
        stocks.append(Stock(
            code=f"M{index:03d}",
            name=f"测试{index}",
            industry=industries[index % len(industries)],
            base_price_cents=500 + index * 37,
            volatility=0.0015 + (index % 5) * 0.0002,
            beta=0.8 + (index % 4) * 0.1,
            gamma=0.9 + (index % 3) * 0.1,
            shares=100000 * (index + 1),
            in_index=True,
        ))
    return Universe(stocks, industries)


def test_same_seed_same_ticks():
    universe = make_universe()
    left = MarketEngine(universe)
    right = MarketEngine(universe)
    for _ in range(100):
        left.tick("公司群", NOW)
        right.tick("公司群", NOW)
    assert left.snapshot("公司群") == right.snapshot("公司群")
    assert left.ensure_chat("公司群").index == right.ensure_chat("公司群").index


def test_chats_diverge():
    universe = make_universe()
    engine = MarketEngine(universe)
    for _ in range(30):
        engine.tick("A群", NOW)
        engine.tick("B群", NOW)
    assert engine.snapshot("A群") != engine.snapshot("B群")


def test_prices_never_non_positive_or_nan():
    universe = make_universe()
    engine = MarketEngine(universe)
    for _ in range(1000):
        engine.tick("群", NOW)
    market = engine.ensure_chat("群")
    for code, price in market.prices.items():
        assert isinstance(price, int)
        assert price >= 1, code
    assert market.index > 0


def test_day_limit_holds():
    universe = make_universe()
    engine = MarketEngine(universe)
    for _ in range(300):
        engine.tick("群", NOW)
    market = engine.ensure_chat("群")
    for stock in universe.stocks:
        open_price = market.day_open[stock.code]
        price = market.prices[stock.code]
        assert int(open_price * 0.85) - 1 <= price <= int(open_price * 1.15) + 1


def test_index_stays_reasonable():
    universe = make_universe()
    engine = MarketEngine(universe)
    for _ in range(1000):
        engine.tick("群", NOW)
    index = engine.ensure_chat("群").index
    assert 500 < index < 1500


def test_history_bounded():
    universe = make_universe(2)
    engine = MarketEngine(universe, history_limit=50)
    for _ in range(200):
        engine.tick("群", NOW)
    history = engine.history_for("群", "M000")
    assert len(history) == 50
    assert history[-1][0] == 200


def test_day_rollover_resets_open():
    universe = make_universe(2)
    engine = MarketEngine(universe)
    engine.tick("群", NOW)
    before = engine.snapshot("群")
    engine.tick("群", NOW + timedelta(days=1))
    market = engine.ensure_chat("群")
    assert market.day == (NOW + timedelta(days=1)).date().isoformat()
    assert market.day_open == before
    assert market.tick_no == 1
    history = engine.history_for("群", "M000")
    assert len(history) == 1
    assert history[-1][0] == 1
    assert len(engine.index_history_for("群")) == 1


def test_default_history_is_one_day():
    universe = make_universe(1)
    engine = MarketEngine(universe)
    assert engine.history_limit == 17280
    for _ in range(17400):
        engine.tick("群", NOW)
    assert len(engine.history_for("群", "M000")) == 17280
    assert len(engine.index_history_for("群")) == 17280


def test_company_price_can_be_set():
    universe = make_universe(2)
    engine = MarketEngine(universe)
    engine.set_company_price("群", "C001", 123, NOW)
    assert engine.price("群", "C001") == 123
    engine.tick("群", NOW)
    assert engine.price("群", "C001") >= 1


def test_company_enters_index_and_is_removed_on_delist():
    universe = make_universe(2)
    engine = MarketEngine(universe)
    company = {"code": "C001", "name": "测试公司", "price_cents": 100,
               "day_open_price_cents": 100,
               "day_open_date": NOW.date().isoformat(), "status": "active"}
    engine.sync_companies("群", [company])
    market = engine.ensure_chat("群")
    assert "C001" in market.companies
    assert engine.price("群", "C001") == 100
    before = market.index
    engine.set_company_price("群", "C001", 200, NOW)
    assert market.index > before

    engine.sync_companies("群", [{**company, "status": "delisted"}])
    assert "C001" not in engine.ensure_chat("群").companies
    assert engine.price("群", "C001") == 0


def test_company_ticks_and_stays_positive():
    universe = make_universe(2)
    engine = MarketEngine(universe)
    company = {"code": "C001", "name": "测试公司", "price_cents": 100,
               "day_open_price_cents": 100,
               "day_open_date": NOW.date().isoformat(), "status": "active"}
    engine.sync_companies("群", [company])
    prices = set()
    for _ in range(50):
        engine.tick("群", NOW)
        prices.add(engine.price("群", "C001"))
    assert all(price >= 1 for price in prices)
    assert len(prices) > 1


def test_fifty_stocks_thousand_ticks_performance():
    universe = make_universe(50)
    engine = MarketEngine(universe)
    started = datetime.now()
    for _ in range(1000):
        engine.tick("群", NOW)
    elapsed = (datetime.now() - started).total_seconds()
    assert elapsed < 2.0, f"1000 ticks took {elapsed:.2f}s"
