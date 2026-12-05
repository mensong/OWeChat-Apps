"""虚拟公司注册、结算、分红、补亏与退市测试。"""
from __future__ import annotations

import pytest

from handwechat_database.config import AppAccount
from handwechat_database.service import DatabaseService
from handwechat_database.store import Store

TS = "2026-12-03T12:00:00+08:00"
TOKEN = "stock-token"
GROUP = "公司群(32)"


@pytest.fixture()
def svc(tmp_path):
    store = Store(tmp_path / "company.db", settings={
        "initial_coins": 200,
        "charm_base": 10.0,
        "charm_decay_period_days": 7,
        "charm_decay_rate": 0.10,
    })
    service = DatabaseService(store, [
        AppAccount("stock-game", TOKEN, frozenset({"stock", "economy"})),
    ], tx_idle_seconds=30)
    yield service
    service.close()


def req(svc, method, path, body=None):
    return svc.handle_request(method, path, body, TOKEN)


def setup_owner(svc, name="张三", coins=1200):
    status, data = req(svc, "POST", "/api/v1/stock/accounts/ensure",
                       {"group": GROUP, "name": name, "ts": TS})
    assert status == 200, data
    if coins > 200:
        status, data = req(svc, "POST", "/api/v1/coins/adjust", {
            "group": GROUP, "name": name, "delta": coins - 200,
            "reason": "stock_welcome", "ts": TS,
            "idempotency_key": f"stock:welcome:公司群:{name}"})
        assert status == 200, data


def account(svc, name="张三"):
    status, data = req(
        svc, "GET", f"/api/v1/stock/accounts?group={GROUP}&name={name}")
    assert status == 200, data
    return data


def register(svc, owner="张三", name="云岭奶茶", key=None, capital=None):
    body = {
        "group": GROUP, "owner": owner, "name": name,
        "idempotency_key": key or f"company:register:公司群:{owner}",
        "ts": TS}
    if capital is not None:
        body["capital_coins"] = capital
    return req(svc, "POST", "/api/v1/companies", body)


def settle(svc, code, period, profit_cents, key, price_cents=None):
    body = {"group": GROUP, "period": period,
            "profit_cents": profit_cents,
            "idempotency_key": key, "ts": TS}
    if price_cents is not None:
        body["price_cents"] = price_cents
    return req(svc, "POST", f"/api/v1/companies/{code}/settle", body)


def trade(svc, code, side, qty, price_cents, key, name="张三"):
    return req(svc, "POST", "/api/v1/stock/trades", {
        "group": GROUP, "name": name, "code": code, "side": side,
        "qty": qty, "price_cents": price_cents, "dispatch_id": key,
        "idempotency_key": f"stock:trade:公司群:{key}", "ts": TS})


def test_register_company(svc):
    setup_owner(svc)
    status, data = register(svc)
    assert status == 200, data
    company = data["company"]
    assert company["code"] == "C001"
    assert company["name"] == "云岭奶茶"
    assert company["owner"] == "张三"
    assert company["price_cents"] == 100
    assert company["cash_cents"] == 30000
    assert company["total_shares"] == 1000
    assert company["owner_shares"] == 600
    assert company["float_shares"] == 400
    assert company["status"] == "active"
    assert company["shareholders"] == [{"name": "张三", "shares": 600}]

    assert account(svc)["player"]["coin_cents"] == 70000

    status, ledger = req(svc, "GET", "/api/v1/ledger?group=公司群&kind=coins")
    reasons = [e["reason"] for e in ledger["entries"]]
    assert "company_register" in reasons


def test_register_idempotent_and_limit(svc):
    setup_owner(svc)
    status, first = register(svc)
    assert status == 200
    status, again = register(svc)
    assert status == 200 and again == first

    status, data = register(svc, name="另一家",
                            key="company:register:公司群:张三:2")
    assert status == 400
    assert data["error_code"] == "COMPANY_LIMIT"


def test_register_requires_coins(svc):
    setup_owner(svc, coins=200)
    status, data = register(svc)
    assert status == 400
    assert data["error_code"] == "INSUFFICIENT_COINS"


def test_register_conflicting_payload(svc):
    setup_owner(svc)
    register(svc)
    status, data = register(svc, name="换个名字")
    assert status == 409
    assert data["error_code"] == "IDEMPOTENCY_CONFLICT"


def test_settle_positive_distributes(svc):
    setup_owner(svc)
    code = register(svc)[1]["company"]["code"]

    status, data = settle(svc, code, "2026-12-03-12", 2000,
                          f"company:settle:公司群:{code}:2026-12-03-12")
    assert status == 200, data
    result = data["result"]
    assert result["profit_cents"] == 2000
    assert result["dividend_cents"] == 400
    assert result["salary_cents"] == 200
    assert result["cash_after_cents"] == 31560
    assert result["price_after_cents"] == 98

    assert account(svc)["player"]["coin_cents"] == 70440
    status, ledger = req(svc, "GET", "/api/v1/ledger?group=公司群&kind=coins")
    reasons = [e["reason"] for e in ledger["entries"]]
    assert reasons.count("company_dividend") == 1
    assert reasons.count("company_salary") == 1

    # 同 key 重放返回第一次结果
    status, again = settle(svc, code, "2026-12-03-12", 2000,
                           f"company:settle:公司群:{code}:2026-12-03-12")
    assert status == 200
    assert again["result"] == result

    # 同一天换 key 也不重复分红
    status, other = settle(svc, code, "2026-12-03-12", 2000,
                           f"company:settle:公司群:{code}:2026-12-03-12:b")
    assert status == 200
    assert other["result"] == result
    assert account(svc)["player"]["coin_cents"] == 70440


def test_register_with_custom_capital(svc):
    setup_owner(svc)
    status, data = register(svc, capital=1000)
    assert status == 200, data
    company = data["company"]
    assert company["cash_cents"] == 80000
    assert company["price_cents"] == 100
    assert account(svc)["player"]["coin_cents"] == 20000

    status, ledger = req(svc, "GET", "/api/v1/ledger?group=公司群&kind=coins")
    register_entry = next(e for e in ledger["entries"]
                          if e["reason"] == "company_register")
    assert register_entry["amount"] == -1000


def test_register_max_capital(svc):
    setup_owner(svc, coins=10200)
    status, data = register(svc, capital=10000)
    assert status == 200, data
    assert data["company"]["cash_cents"] == 980000
    assert account(svc)["player"]["coin_cents"] == 20000


def test_register_rejects_capital_out_of_range(svc):
    setup_owner(svc)
    for capital in (400, 10001):
        status, data = register(svc, capital=capital,
                                key=f"company:register:公司群:张三:{capital}")
        assert status == 400
        assert data["error_code"] == "INVALID_CAPITAL"
    status, data = req(svc, "GET", f"/api/v1/companies?group={GROUP}")
    assert data["companies"] == []


def test_sync_company_prices(svc):
    setup_owner(svc)
    code = register(svc)[1]["company"]["code"]
    status, data = req(svc, "POST", "/api/v1/companies/prices", {
        "group": GROUP,
        "prices": [{"code": code, "price_cents": 130}],
        "ts": TS})
    assert status == 200, data
    assert data["updated"] == 1
    status, detail = req(
        svc, "GET", f"/api/v1/companies/{code}?group={GROUP}")
    assert detail["company"]["price_cents"] == 130

    status, data = req(svc, "POST", "/api/v1/companies/prices", {
        "group": GROUP, "prices": [{"code": code, "price_cents": 0}],
        "ts": TS})
    assert status == 400


def test_sell_uses_owner_shares_when_float_short(svc):
    setup_owner(svc)
    code = register(svc)[1]["company"]["code"]
    status, data = trade(svc, code, "buy", 100, 100, "b1")
    assert status == 200, data
    assert data["position"]["qty"] == 100

    status, data = trade(svc, code, "sell", 200, 100, "s1")
    assert status == 200, data
    assert data["trade"]["owner_qty"] == 100
    assert data["trade"]["float_qty"] == 100
    assert data["position"] is None
    company = data["trade"]["company"]
    assert company["owner_shares"] == 500
    assert company["float_shares"] == 500
    assert company["price_cents"] == 99
    assert data["player"]["coin_cents"] == 80000
    status, detail = req(
        svc, "GET", f"/api/v1/companies/{code}?group={GROUP}")
    assert detail["company"]["shareholders"] == [
        {"name": "张三", "shares": 500}]

    status, again = trade(svc, code, "sell", 200, 100, "s1")
    assert status == 200
    assert again == data

    setup_owner(svc, name="李四")
    status, data = trade(svc, code, "sell", 1, 100, "s2", name="李四")
    assert status == 400
    assert data["error_code"] == "INSUFFICIENT_POSITION"

    status, data = trade(svc, code, "sell", 700, 100, "s3")
    assert status == 400
    assert data["error_code"] == "INSUFFICIENT_POSITION"

    status, data = trade(svc, code, "sell", 500, 100, "s4")
    assert status == 200, data
    assert data["trade"]["owner_qty"] == 500
    assert data["trade"]["float_qty"] == 0
    assert data["trade"]["company"]["owner_shares"] == 0
    assert data["trade"]["company"]["float_shares"] == 1000
    assert data["player"]["coin_cents"] == 130000


def test_settle_pays_tradable_shareholders(svc):
    setup_owner(svc)
    setup_owner(svc, name="王五")
    code = register(svc)[1]["company"]["code"]
    status, data = trade(svc, code, "buy", 100, 100, "b1", name="王五")
    assert status == 200, data

    status, data = settle(svc, code, "2026-12-03-12", 10000,
                          f"company:settle:公司群:{code}:2026-12-03-12")
    assert status == 200, data
    result = data["result"]
    assert result["dividend_cents"] == 2000
    assert result["salary_cents"] == 1000
    # 老板 600 股得 1200 分，王五 100 股得 200 分，未持有的流通股回补现金
    assert result["cash_after_cents"] == 37600
    assert account(svc, "王五")["player"]["coin_cents"] == 110200
    assert account(svc)["player"]["coin_cents"] == 72200

    status, ledger = req(svc, "GET", "/api/v1/ledger?group=公司群&kind=coins")
    dividends = [e for e in ledger["entries"]
                 if e["reason"] == "company_dividend"]
    assert len(dividends) == 2


def test_settle_loss_owner_covers_then_stays_active(svc):
    setup_owner(svc)
    code = register(svc)[1]["company"]["code"]
    status, data = settle(svc, code, "2026-12-03-12", -35000,
                          f"company:settle:公司群:{code}:2026-12-03-12")
    assert status == 200, data
    assert data["covered_cents"] == 5000
    assert data["company"]["cash_cents"] == 0
    assert data["company"]["status"] == "active"
    assert account(svc)["player"]["coin_cents"] == 65000

    status, ledger = req(svc, "GET", "/api/v1/ledger?group=公司群&kind=coins")
    reasons = [e["reason"] for e in ledger["entries"]]
    assert "company_loss_cover" in reasons


def test_loss_cover_is_capped_per_day(svc):
    setup_owner(svc)
    code = register(svc)[1]["company"]["code"]

    status, data = settle(svc, code, "2026-12-03-12", -35000,
                          f"company:settle:公司群:{code}:2026-12-03-12")
    assert status == 200, data
    assert data["covered_cents"] == 5000
    assert data["company"]["cash_cents"] == 0

    # 当天已补 5000 分；日上限按日初余额 70000 的 10%（7000）计，剩余 2000
    status, data = settle(svc, code, "2026-12-03-13", -35000,
                          f"company:settle:公司群:{code}:2026-12-03-13")
    assert status == 200, data
    assert data["covered_cents"] == 2000
    assert data["company"]["cash_cents"] == -33000
    assert data["company"]["status"] == "delisted"
    assert account(svc)["player"]["coin_cents"] == 63000


def test_settle_bankruptcy_delists_and_liquidates(svc):
    setup_owner(svc)
    code = register(svc)[1]["company"]["code"]

    status, data = trade(svc, code, "buy", 10, 100, "b1")
    assert status == 200, data
    assert data["position"]["qty"] == 10
    status, detail = req(
        svc, "GET", f"/api/v1/companies/{code}?group={GROUP}")
    assert detail["company"]["float_shares"] == 390
    # 买入产生约 0.5% 的股价冲击
    assert detail["company"]["price_cents"] == 101

    before = account(svc)["player"]["coin_cents"]
    status, data = settle(svc, code, "2026-12-03-12", -40000,
                          f"company:settle:公司群:{code}:2026-12-03-12")
    assert status == 200, data
    assert data["company"]["status"] == "delisted"
    assert data["covered_cents"] == 6900

    after = account(svc)
    assert after["positions"] == []
    # 补亏 6900 分后，持仓按最后价 80 分清算 10 股
    assert after["player"]["coin_cents"] == before - 6900 + 980

    status, data = trade(svc, code, "buy", 1, 80, "b2")
    assert status == 400
    assert data["error_code"] in ("COMPANY_DELISTED", "INSUFFICIENT_FLOAT")

    # 同日重放仍返回幂等结果
    status, again = settle(svc, code, "2026-12-03-12", -40000,
                           f"company:settle:公司群:{code}:2026-12-03-12")
    assert status == 200
    assert again["company"]["status"] == "delisted"


def test_settle_price_is_limited(svc):
    setup_owner(svc)
    code = register(svc)[1]["company"]["code"]
    status, data = settle(svc, code, "2026-12-03-12", 2000,
                          f"company:settle:公司群:{code}:2026-12-03-12",
                          price_cents=1000)
    assert status == 200, data
    assert data["result"]["price_after_cents"] == 102


def test_settle_rejects_delisted_new_day(svc):
    setup_owner(svc)
    code = register(svc)[1]["company"]["code"]
    settle(svc, code, "2026-12-03-12", -40000,
           f"company:settle:公司群:{code}:2026-12-03-12")
    status, data = settle(svc, code, "2026-12-04-12", 1000,
                          f"company:settle:公司群:{code}:2026-12-04-12")
    assert status == 400
    assert data["error_code"] == "COMPANY_DELISTED"


def test_company_list_and_detail(svc):
    setup_owner(svc)
    code = register(svc)[1]["company"]["code"]
    status, data = req(svc, "GET", f"/api/v1/companies?group={GROUP}")
    assert status == 200, data
    assert [c["code"] for c in data["companies"]] == [code]
    assert data["companies"][0]["market_cap_cents"] == 100 * 1000

    status, data = req(
        svc, "GET", f"/api/v1/companies/{code}?group={GROUP}")
    assert status == 200, data
    assert data["company"]["code"] == code

    status, data = req(
        svc, "GET", f"/api/v1/companies/C9999?group={GROUP}")
    assert status == 404
    assert data["error_code"] == "UNKNOWN_CODE"


def test_delist_endpoint_is_idempotent(svc):
    setup_owner(svc)
    code = register(svc)[1]["company"]["code"]
    status, data = req(svc, "POST", f"/api/v1/companies/{code}/delist",
                       {"group": GROUP, "ts": TS})
    assert status == 200, data
    assert data["company"]["status"] == "delisted"
    status, again = req(svc, "POST", f"/api/v1/companies/{code}/delist",
                        {"group": GROUP, "ts": TS})
    assert status == 200
    assert again["liquidated"] == []
