"""股票账户、成交、排行与金币分精度测试。"""
from __future__ import annotations

import sqlite3

import pytest

from handwechat_database.config import AppAccount
from handwechat_database.service import DatabaseService
from handwechat_database.store import Store

TS = "2026-12-03T12:00:00+08:00"
TOKEN = "stock-token"
GROUP = "公司群(32)"


@pytest.fixture()
def svc(tmp_path):
    store = Store(tmp_path / "stock.db", settings={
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


def req(svc, method, path, body=None, token=TOKEN):
    return svc.handle_request(method, path, body, token)


def ensure(svc, name="张三"):
    status, data = req(svc, "POST", "/api/v1/stock/accounts/ensure",
                       {"group": GROUP, "name": name, "ts": TS})
    assert status == 200, data
    return data


def welcome(svc, name="张三"):
    status, data = req(svc, "POST", "/api/v1/coins/adjust", {
        "group": GROUP, "name": name, "delta": 1000,
        "reason": "stock_welcome", "ts": TS,
        "idempotency_key": f"stock:welcome:公司群:{name}"})
    assert status == 200, data
    return data


def trade(svc, code, side, qty, price_cents, key, name="张三"):
    return req(svc, "POST", "/api/v1/stock/trades", {
        "group": GROUP, "name": name, "code": code, "side": side,
        "qty": qty, "price_cents": price_cents, "dispatch_id": key,
        "idempotency_key": f"stock:trade:公司群:{key}", "ts": TS})


def test_migration_backfills_coin_cents(tmp_path):
    db = tmp_path / "legacy.db"
    conn = sqlite3.connect(db)
    conn.executescript("""
        CREATE TABLE players (
          group_key TEXT NOT NULL, name TEXT NOT NULL,
          coins INTEGER NOT NULL DEFAULT 200, charm REAL NOT NULL DEFAULT 10,
          charm_anchor TEXT NOT NULL, master TEXT, enslaved_at TEXT,
          is_phantom INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL,
          last_seen_at TEXT NOT NULL, last_signin_date TEXT,
          signin_streak INTEGER NOT NULL DEFAULT 0, last_work_at TEXT,
          last_rebel_at TEXT, PRIMARY KEY (group_key, name));
        INSERT INTO players (group_key, name, coins, charm, charm_anchor,
                             created_at, last_seen_at)
        VALUES ('群', '张三', 1200, 10, '2026-12-01T00:00:00+08:00',
                '2026-12-01T00:00:00+08:00', '2026-12-01T00:00:00+08:00');
    """)
    conn.commit()
    conn.close()

    store = Store(db)
    try:
        player = store.get_player("群", "张三")
        assert player.coins == 1200
        assert player.coin_cents == 120000
    finally:
        store.close()

    # 迁移可重复执行，不覆盖已有分精度
    store = Store(db)
    try:
        conn = store._conn
        conn.execute("UPDATE players SET coin_cents=120050")
        conn.commit()
    finally:
        store.close()
    store = Store(db)
    try:
        assert store.get_player("群", "张三").coin_cents == 120050
    finally:
        store.close()


def test_ensure_account_has_cents_and_positions(svc):
    data = ensure(svc)
    assert data["player"]["coins"] == 200
    assert data["player"]["coin_cents"] == 20000
    assert data["positions"] == []
    assert data["welcome_granted"] is False
    assert data["trades_today"] == 0


def test_welcome_is_idempotent(svc):
    ensure(svc)
    assert welcome(svc)["coins"] == 1200
    assert welcome(svc)["coins"] == 1200
    status, data = req(svc, "GET",
                       f"/api/v1/stock/accounts?group={GROUP}&name=张三")
    assert status == 200, data
    assert data["player"]["coin_cents"] == 120000
    assert data["welcome_granted"] is True


def test_buy_and_sell_keep_cents(svc):
    ensure(svc)
    welcome(svc)

    status, data = trade(svc, "F001", "buy", 10, 1050, "d1")
    assert status == 200, data
    assert data["trade"] == {"side": "buy", "qty": 10,
                             "price_cents": 1050, "amount_cents": 10500,
                             "owner_qty": 0, "float_qty": 10}
    assert data["player"] == {"coins": 1095, "coin_cents": 109500}
    assert data["position"] == {"code": "F001", "qty": 10,
                                "cost_cents": 10500}

    status, data = trade(svc, "F001", "sell", 4, 1000, "d2")
    assert status == 200, data
    assert data["player"]["coin_cents"] == 113500
    assert data["position"] == {"code": "F001", "qty": 6,
                                "cost_cents": 6300}

    status, data = trade(svc, "F001", "sell", 6, 1000, "d3")
    assert status == 200, data
    assert data["position"] is None
    assert data["player"]["coin_cents"] == 119500

    status, data = req(svc, "GET", "/api/v1/ledger?group=公司群&kind=coins")
    assert status == 200
    reasons = [e["reason"] for e in data["entries"]]
    assert reasons.count("stock_buy") == 1
    assert reasons.count("stock_sell") == 2


def test_insufficient_coins_leaves_balance(svc):
    ensure(svc)
    status, data = trade(svc, "F001", "buy", 100, 1050, "d1")
    assert status == 400
    assert data["ok"] is False
    assert data["error_code"] == "INSUFFICIENT_COINS"
    status, account = req(
        svc, "GET", f"/api/v1/stock/accounts?group={GROUP}&name=张三")
    assert account["player"]["coin_cents"] == 20000
    assert account["positions"] == []


def test_insufficient_position(svc):
    ensure(svc)
    status, data = trade(svc, "F001", "sell", 1, 1050, "d1")
    assert status == 400
    assert data["error_code"] == "INSUFFICIENT_POSITION"


def test_invalid_qty(svc):
    ensure(svc)
    status, data = trade(svc, "F001", "buy", 0, 1050, "d1")
    assert status == 400
    assert data["error_code"] == "INVALID_QTY"


def test_trade_idempotency(svc):
    ensure(svc)
    welcome(svc)
    status, first = trade(svc, "F001", "buy", 10, 1050, "same")
    assert status == 200
    status, again = trade(svc, "F001", "buy", 10, 1050, "same")
    assert status == 200
    assert again == first

    status, conflict = trade(svc, "F001", "buy", 20, 1050, "same")
    assert status == 409
    assert conflict["error_code"] == "IDEMPOTENCY_CONFLICT"

    # 重投递时 ts 会变化，不应视为不同请求
    status, replay = req(svc, "POST", "/api/v1/stock/trades", {
        "group": GROUP, "name": "张三", "code": "F001", "side": "buy",
        "qty": 10, "price_cents": 1050, "dispatch_id": "same",
        "idempotency_key": "stock:trade:公司群:same",
        "ts": "2026-12-03T12:00:09+08:00"})
    assert status == 200
    assert replay == first

    status, account = req(
        svc, "GET", f"/api/v1/stock/accounts?group={GROUP}&name=张三")
    assert account["positions"][0]["qty"] == 10


def test_rank_snapshot_and_read(svc):
    ensure(svc, "张三")
    ensure(svc, "李四")
    status, data = req(svc, "POST", "/api/v1/stock/ranks/snapshot", {
        "group": GROUP,
        "rows": [{"name": "张三", "total_cents": 125000},
                 {"name": "李四", "total_cents": 118000}],
        "ts": TS})
    assert status == 200, data
    assert data["saved"] == 2

    status, data = req(svc, "GET", f"/api/v1/stock/ranks?group={GROUP}&limit=10")
    assert status == 200, data
    assert [e["name"] for e in data["entries"]] == ["张三", "李四"]
    assert data["entries"][0]["rank"] == 1
    assert data["entries"][0]["total_cents"] == 125000


def test_unknown_company_code(svc):
    ensure(svc)
    status, data = trade(svc, "C9999", "buy", 1, 100, "d1")
    assert status == 404
    assert data["error_code"] == "UNKNOWN_CODE"


def test_migrates_old_stock_codes(tmp_path):
    db = tmp_path / "codes.db"
    store = Store(db)
    store.ensure_player("群", "张三", TS)
    with store.transaction():
        store._conn.execute(
            "INSERT INTO stock_positions "
            "(group_key, name, code, qty, cost_cents, updated_at) "
            "VALUES ('群', '张三', 'MOCK001', 10, 1000, ?)", (TS,))
        store._conn.execute(
            "INSERT INTO stock_trades "
            "(dispatch_id, group_key, name, code, side, qty, price_cents, "
            "amount_cents, created_at) VALUES "
            "(NULL, '群', '张三', 'MOCK001', 'buy', 10, 100, 1000, ?)", (TS,))
        store._conn.execute(
            "INSERT INTO companies "
            "(group_key, code, name, owner, total_shares, owner_shares, "
            "float_shares, cash_cents, price_cents, capital_cents, "
            "day_open_price_cents, day_open_date, status, created_at, "
            "updated_at) VALUES "
            "('群', 'C0001', '旧公司', '张三', 1000, 600, 400, 30000, 100, "
            "50000, 100, '2026-12-03', 'active', ?, ?)", (TS, TS))
        store._conn.execute(
            "INSERT INTO company_shareholders "
            "(group_key, code, name, shares, updated_at) "
            "VALUES ('群', 'C0001', '张三', 600, ?)", (TS,))
    store.close()

    store = Store(db)
    try:
        assert store.get_stock_position("群", "张三", "F001")["qty"] == 10
        assert store.get_stock_position("群", "张三", "MOCK001") is None
        assert store.get_company("群", "C001")["name"] == "旧公司"
        assert store.list_company_shareholders("群", "C001")[0]["name"] == "张三"
        trades = store._conn.execute(
            "SELECT code FROM stock_trades").fetchall()
        assert [row["code"] for row in trades] == ["F001"]
    finally:
        store.close()


def test_group_scope_isolated(svc):
    ensure(svc, "张三")
    status, data = req(svc, "GET",
                       "/api/v1/stock/accounts?group=另一个群&name=张三")
    assert status == 404


def test_old_players_api_still_returns_int_coins(svc):
    ensure(svc)
    status, data = req(svc, "GET", f"/api/v1/players?group={GROUP}&name=张三")
    assert status == 200
    assert isinstance(data["player"]["coins"], int)
    assert isinstance(data["player"]["coin_cents"], int)
