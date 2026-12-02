"""HTTP 端到端测试：真实 socket、鉴权、幂等与事务会话。"""
from __future__ import annotations

import threading
from http.server import ThreadingHTTPServer

import pytest

from handwechat_database.client import (AuthError, DatabaseClient,
                                        HttpTransport)
from handwechat_database.config import AppAccount
from handwechat_database.server import build_server
from handwechat_database.service import DatabaseService
from handwechat_database.store import Store

TS = "2026-11-30T12:00:00+08:00"


@pytest.fixture()
def http_env(tmp_path):
    store = Store(tmp_path / "http.db",
                  settings={"initial_coins": 200, "charm_base": 10.0,
                            "charm_decay_period_days": 7,
                            "charm_decay_rate": 0.1})
    service = DatabaseService(store, [
        AppAccount("mono", "mono-token", frozenset({"economy"})),
        AppAccount("game", "game-token", frozenset({"game", "economy", "admin"})),
    ], tx_idle_seconds=30)
    server = build_server("127.0.0.1", 0, service)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    yield base
    server.shutdown()
    server.server_close()
    service.close()


def test_http_roundtrip(http_env):
    client = DatabaseClient(HttpTransport(http_env), "mono-token")
    try:
        created = client.ensure_player("888 种田大队 (71)", "张三", ts=TS)
        assert created["player"]["group_key"] == "888种田大队"
        assert created["player"]["coins"] == 200

        reward = client.rewards("888种田大队", "张三", "monopoly",
                               "http-1", coins=500, charm=2.5, ts=TS)
        assert reward["coins"] == 700 and reward["charm"] == 12.5

        again = client.rewards("888种田大队", "张三", "monopoly",
                              "http-1", coins=500, charm=2.5, ts=TS)
        assert again == reward

        player = client.get_player("888种田大队", "张三", now=TS)
        assert player["player"]["coins"] == 700

        summary = client.ledger_summary("888种田大队", "张三", "coins")
        assert summary["count"] == 1
        assert summary["income"] == 500
        assert summary["net"] == 500
        assert summary["reasons"][0]["reason"] == "monopoly"
        entries = client.ledger("888种田大队", "张三", "coins",
                               actor_only=True)["entries"]
        assert len(entries) == 1

        ranks = client.ranks("888种田大队", "coins", active_only=False)
        assert ranks["entries"][0]["name"] == "张三"
    finally:
        client.close()


def test_http_tx_roundtrip(http_env):
    client = DatabaseClient(HttpTransport(http_env), "game-token")
    try:
        tx_id = client.begin_tx()
        client.call("upsert_player", "群", "李四", TS, tx_id=tx_id)
        client.call("adjust_coins", "群", "李四", 30, "test", None, TS,
                    tx_id=tx_id)
        client.commit(tx_id)
        player = client.get_player("群", "李四", now=TS)
        assert player["player"]["coins"] == 230
    finally:
        client.close()


def test_http_tx_rollback(http_env):
    client = DatabaseClient(HttpTransport(http_env), "game-token")
    try:
        tx_id = client.begin_tx()
        client.call("upsert_player", "群", "王五", TS, tx_id=tx_id)
        client.rollback(tx_id)
        with pytest.raises(LookupError):
            client.get_player("群", "王五", now=TS)
    finally:
        client.close()


def test_http_auth_error(http_env):
    client = DatabaseClient(HttpTransport(http_env), "bad-token")
    try:
        with pytest.raises(AuthError):
            client.ensure_player("群", "张三", ts=TS)
    finally:
        client.close()


def test_server_refuses_duplicate_port(tmp_path):
    store = Store(tmp_path / "dup.db",
                  settings={"initial_coins": 200, "charm_base": 10.0,
                            "charm_decay_period_days": 7,
                            "charm_decay_rate": 0.1})
    service = DatabaseService(store, [
        AppAccount("game", "game-token", frozenset({"game"})),
    ], tx_idle_seconds=30)
    server = build_server("127.0.0.1", 0, service)
    try:
        with pytest.raises(OSError):
            build_server("127.0.0.1", server.server_address[1], service)
    finally:
        server.server_close()
        service.close()


def test_handle_error_suppresses_client_disconnect(tmp_path, monkeypatch):
    store = Store(tmp_path / "err.db",
                  settings={"initial_coins": 200, "charm_base": 10.0,
                            "charm_decay_period_days": 7,
                            "charm_decay_rate": 0.1})
    service = DatabaseService(store, [
        AppAccount("game", "game-token", frozenset({"game"})),
    ], tx_idle_seconds=30)
    server = build_server("127.0.0.1", 0, service)
    calls = []
    monkeypatch.setattr(
        ThreadingHTTPServer, "handle_error",
        lambda self, request, address: calls.append((request, address)),
    )
    try:
        try:
            raise ConnectionResetError("reset")
        except ConnectionResetError:
            server.handle_error(None, ("127.0.0.1", 1234))
        assert calls == []

        try:
            raise RuntimeError("real error")
        except RuntimeError:
            server.handle_error(None, ("127.0.0.1", 1234))
        assert len(calls) == 1
    finally:
        server.server_close()
        service.close()
