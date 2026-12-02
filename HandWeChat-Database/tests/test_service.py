"""服务端 API 与事务行为测试。"""
from __future__ import annotations

from urllib.parse import urlencode

import pytest

from handwechat_database.config import AppAccount
from handwechat_database.service import DatabaseService
from handwechat_database.store import Store

TS = "2026-11-30T12:00:00+08:00"
OLD_TS = "2026-11-22T12:00:00+08:00"


@pytest.fixture()
def svc(tmp_path):
    store = Store(
        tmp_path / "test.db",
        settings={
            "initial_coins": 200,
            "charm_base": 10.0,
            "charm_decay_period_days": 7,
            "charm_decay_rate": 0.10,
        },
    )
    service = DatabaseService(store, [
        AppAccount("game", "game-token", frozenset({"game", "economy", "admin"})),
        AppAccount("mono", "mono-token", frozenset({"economy"})),
        AppAccount("reader", "reader-token", frozenset({"economy"})),
    ], tx_idle_seconds=30)
    yield service
    service.close()


def req(svc, method, path, body=None, token="mono-token"):
    return svc.handle_request(method, path, body, token)


def ensure(svc, group, name, token="mono-token"):
    status, data = req(svc, "POST", "/api/v1/players/ensure",
                       {"group": group, "name": name, "ts": TS}, token)
    assert status == 200, data
    return data["player"]


def test_health_needs_no_auth(svc):
    status, data = req(svc, "GET", "/health", token=None)
    assert status == 200
    assert data["status"] == "ok"


def test_auth_rejects_bad_token(svc):
    status, data = req(svc, "GET", "/api/v1/players?group=g", token="nope")
    assert status == 401
    assert data["code"] == "unauthorized"


def test_ensure_and_get_normalizes_group(svc):
    player = ensure(svc, "888 种田大队 (71)", "张三")
    assert player["group_key"] == "888种田大队"
    status, data = req(
        svc, "GET",
        "/api/v1/players?group=888种田大队&name=张三&now=" + TS)
    assert status == 200
    assert data["player"]["coins"] == 200
    assert data["player"]["charm"] == 10.0


def test_coins_adjust_and_insufficient(svc):
    ensure(svc, "群", "张三")
    status, data = req(svc, "POST", "/api/v1/coins/adjust",
                       {"group": "群", "name": "张三", "delta": 100,
                        "reason": "test", "ts": TS})
    assert status == 200, data
    assert data["coins"] == 300

    status, data = req(svc, "POST", "/api/v1/coins/adjust",
                       {"group": "群", "name": "张三", "delta": -1000,
                        "reason": "test", "ts": TS})
    assert status == 400
    assert "insufficient" in data["error"]


def test_coins_idempotency(svc):
    ensure(svc, "群", "张三")
    body = {"group": "群", "name": "张三", "delta": 100, "reason": "test",
            "idempotency_key": "k1", "ts": TS}
    status, data = req(svc, "POST", "/api/v1/coins/adjust", body)
    assert status == 200 and data["coins"] == 300
    status, data = req(svc, "POST", "/api/v1/coins/adjust", body)
    assert status == 200 and data["coins"] == 300

    body2 = dict(body, delta=200)
    status, data = req(svc, "POST", "/api/v1/coins/adjust", body2)
    assert status == 409


def test_charm_adjust(svc):
    ensure(svc, "群", "张三")
    status, data = req(svc, "POST", "/api/v1/charm/adjust",
                       {"group": "群", "name": "张三", "delta": 5,
                        "reason": "test", "ts": TS})
    assert status == 200, data
    assert data["charm"] == 15.0


def test_rewards_atomic_and_idempotent(svc):
    body = {"group": "群", "name": "张三", "coins": 500, "charm": 2.5,
            "reason": "monopoly", "idempotency_key": "m-1", "ts": TS}
    status, data = req(svc, "POST", "/api/v1/rewards", body)
    assert status == 200, data
    assert data["coins"] == 700
    assert data["charm"] == 12.5

    status, data = req(svc, "POST", "/api/v1/rewards", body)
    assert status == 200, data
    assert data["coins"] == 700
    assert data["charm"] == 12.5

    bad = dict(body, coins=999)
    status, data = req(svc, "POST", "/api/v1/rewards", bad)
    assert status == 409


def test_rewards_requires_idempotency_key(svc):
    status, data = req(svc, "POST", "/api/v1/rewards",
                       {"group": "群", "name": "张三", "coins": 10,
                        "reason": "x", "ts": TS})
    assert status == 400
    assert "idempotency_key" in data["error"]


def test_transfer(svc):
    ensure(svc, "群", "张三")
    ensure(svc, "群", "李四")
    status, data = req(svc, "POST", "/api/v1/transfers",
                       {"group": "群", "from": "张三", "to": "李四",
                        "amount": 50, "reason": "gift", "ts": TS})
    assert status == 200, data
    assert data["from_coins"] == 150
    assert data["to_coins"] == 250

    status, data = req(svc, "POST", "/api/v1/transfers",
                       {"group": "群", "from": "张三", "to": "李四",
                        "amount": 1000, "reason": "gift", "ts": TS})
    assert status == 400


def test_internal_tx_commit_and_rollback(svc):
    status, data = req(svc, "POST", "/api/v1/internal/tx", {}, "game-token")
    assert status == 200
    tx_id = data["tx_id"]

    status, data = req(svc, "POST", "/api/v1/internal/call", {
        "tx_id": tx_id, "method": "upsert_player",
        "args": ["群", "王五", TS]}, "game-token")
    assert status == 200, data
    assert data["result"]["name"] == "王五"

    status, data = req(svc, "POST", "/api/v1/internal/call", {
        "tx_id": tx_id, "method": "adjust_coins",
        "args": ["群", "王五", 50, "test", None, TS]}, "game-token")
    assert status == 200, data
    assert data["result"] == 250

    status, _ = req(svc, "POST", f"/api/v1/internal/tx/{tx_id}/rollback",
                    {}, "game-token")
    assert status == 200

    status, data = req(svc, "GET", "/api/v1/players?group=群&name=王五")
    assert status == 404

    status, data = req(svc, "POST", "/api/v1/internal/tx", {}, "game-token")
    tx_id = data["tx_id"]
    req(svc, "POST", "/api/v1/internal/call", {
        "tx_id": tx_id, "method": "upsert_player",
        "args": ["群", "王五", TS]}, "game-token")
    req(svc, "POST", "/api/v1/internal/call", {
        "tx_id": tx_id, "method": "adjust_coins",
        "args": ["群", "王五", 50, "test", None, TS]}, "game-token")
    status, _ = req(svc, "POST", f"/api/v1/internal/tx/{tx_id}/commit",
                    {}, "game-token")
    assert status == 200
    status, data = req(svc, "GET", "/api/v1/players?group=群&name=王五")
    assert status == 200
    assert data["player"]["coins"] == 250


def test_internal_rejects_unknown_method(svc):
    status, _data = req(svc, "POST", "/api/v1/internal/call", {
        "method": "close", "args": []}, "game-token")
    assert status == 403


def test_charm_decay_on_read(svc):
    ensure(svc, "群", "张三")
    status, data = req(svc, "POST", "/api/v1/internal/call", {
        "method": "update_charm",
        "args": ["群", "张三", 100.0, OLD_TS, "test"]}, "game-token")
    assert status == 200, data

    status, data = req(
        svc, "GET", "/api/v1/players?group=群&name=张三&now=" + TS)
    assert status == 200, data
    assert data["player"]["charm"] == 91.0


def test_ranks_and_ledger(svc):
    ensure(svc, "群", "张三")
    ensure(svc, "群", "李四")
    req(svc, "POST", "/api/v1/coins/adjust",
        {"group": "群", "name": "张三", "delta": 100, "reason": "test", "ts": TS})
    req(svc, "POST", "/api/v1/internal/call", {
        "method": "set_player_field",
        "args": ["群", "张三", "last_signin_date", "2026-11-30"]}, "game-token")
    req(svc, "POST", "/api/v1/internal/call", {
        "method": "set_player_field",
        "args": ["群", "李四", "last_signin_date", "2026-11-30"]}, "game-token")

    status, data = req(svc, "GET", "/api/v1/ranks?group=群&metric=coins")
    assert status == 200, data
    assert data["entries"][0] == {"name": "张三", "value": 300}

    status, data = req(svc, "GET", "/api/v1/ledger?group=群&kind=coins")
    assert status == 200, data
    assert len(data["entries"]) == 1
    assert data["entries"][0]["app_id"] == "mono"


def test_ledger_actor_filter_and_summary(svc):
    ensure(svc, "群", "张三")
    ensure(svc, "群", "李四")
    req(svc, "POST", "/api/v1/coins/adjust",
        {"group": "群", "name": "张三", "delta": 100,
         "reason": "signin", "ts": TS})
    req(svc, "POST", "/api/v1/coins/adjust",
        {"group": "群", "name": "张三", "delta": -30,
         "reason": "gift", "ts": TS})
    req(svc, "POST", "/api/v1/transfers",
        {"group": "群", "from": "张三", "to": "李四", "amount": 50,
         "reason": "transfer", "ts": TS})

    base = {"group": "群", "name": "张三", "kind": "coins"}
    status, data = req(
        svc, "GET",
        "/api/v1/ledger?" + urlencode({**base, "actor_only": "true"}))
    assert status == 200, data
    assert len(data["entries"]) == 3
    assert all(e["actor"] == "张三" for e in data["entries"])

    status, data = req(
        svc, "GET",
        "/api/v1/ledger?" + urlencode({**base, "actor_only": "false"}))
    assert status == 200, data
    assert len(data["entries"]) == 4

    status, data = req(
        svc, "GET",
        "/api/v1/ledger/summary?" + urlencode({
            **base, "actor_only": "true", "since": TS,
            "until": "2026-11-30T13:00:00+08:00"}))
    assert status == 200, data
    assert data["count"] == 3
    assert data["income"] == 100
    assert data["expense"] == 80
    assert data["net"] == 20
    reasons = {row["reason"]: row for row in data["reasons"]}
    assert reasons["signin"]["amount"] == 100
    assert reasons["gift"]["amount"] == -30
    assert reasons["transfer"]["amount"] == -50


def test_charm_ledger_summary(svc):
    ensure(svc, "群", "张三")
    req(svc, "POST", "/api/v1/charm/adjust",
        {"group": "群", "name": "张三", "delta": 5,
         "reason": "gift", "ts": TS})
    status, data = req(
        svc, "GET",
        "/api/v1/ledger/summary?" + urlencode({
            "group": "群", "name": "张三", "kind": "charm",
            "actor_only": "true"}))
    assert status == 200, data
    assert data["count"] == 1
    assert data["income"] == 5.0
    assert data["reasons"][0]["reason"] == "gift"


def test_admin_settings(svc):
    status, data = req(svc, "PUT", "/api/v1/admin/settings",
                       {"charm_base": 20.0}, "game-token")
    assert status == 200, data
    assert data["charm_base"] == 20.0

    status, data = req(svc, "GET", "/api/v1/admin/settings", None, "game-token")
    assert status == 200
    assert data["charm_base"] == 20.0


def test_admin_delete_phantoms_needs_only_group(svc):
    status, data = req(svc, "POST", "/api/v1/admin/players",
                       {"action": "delete_phantoms", "group": "群"},
                       "game-token")
    assert status == 200, data
    assert data["deleted"] == 0


def test_rejects_non_string_group_or_name(svc):
    status, data = req(svc, "POST", "/api/v1/players/ensure",
                       {"group": 123, "name": []}, "mono-token")
    assert status == 400
    assert "group" in data["error"]


def test_in_memory_tx_shares_database():
    store = Store(":memory:", settings={"initial_coins": 200,
                                        "charm_base": 10.0,
                                        "charm_decay_period_days": 7,
                                        "charm_decay_rate": 0.1})
    service = DatabaseService(store, [
        AppAccount("game", "game-token",
                   frozenset({"game", "economy", "admin"})),
    ], tx_idle_seconds=30)
    try:
        status, data = req(service, "POST", "/api/v1/internal/tx",
                           {}, "game-token")
        assert status == 200
        tx_id = data["tx_id"]
        req(service, "POST", "/api/v1/internal/call", {
            "tx_id": tx_id, "method": "upsert_player",
            "args": ["群", "张三", TS]}, "game-token")
        status, _ = req(service, "POST",
                        f"/api/v1/internal/tx/{tx_id}/commit", {}, "game-token")
        assert status == 200
        status, data = req(service, "GET",
                           "/api/v1/players?group=群&name=张三", token="game-token")
        assert status == 200, data
        assert data["player"]["coins"] == 200
    finally:
        service.close()
