"""StoreClient 真实 HTTP 链路测试：验证序列化、异常映射与事务会话。"""
from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

from game.database_backend import _ensure_service_package
from game.store_client import StoreClient

_ensure_service_package()

from handwechat_database.config import AppAccount  # noqa: E402
from handwechat_database.server import build_server  # noqa: E402
from handwechat_database.service import DatabaseService  # noqa: E402
from handwechat_database.store import Store  # noqa: E402

TS = "2026-11-30T12:00:00+08:00"
TZ = timezone(timedelta(hours=8))


def build_client(tmp_path):
    store = Store(tmp_path / "http.db",
                  settings={"initial_coins": 200, "charm_base": 10.0,
                            "charm_decay_period_days": 7,
                            "charm_decay_rate": 0.1})
    service = DatabaseService(store, [
        AppAccount("game", "game-token",
                   frozenset({"game", "economy", "admin"})),
    ], tx_idle_seconds=30)
    server = build_server("127.0.0.1", 0, service)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    client = StoreClient(
        base_url=f"http://127.0.0.1:{server.server_address[1]}",
        token="game-token",
    )
    return client, server, service


def test_store_client_http_roundtrip(tmp_path):
    client, server, service = build_client(tmp_path)
    try:
        player = client.upsert_player("888种田大队", "张三", TS)
        assert player.group_key == "888种田大队"
        assert player.coins == 200

        with client.transaction():
            client.adjust_coins("888种田大队", "张三", 100, "signin", None, TS)
            client.incr_daily("888种田大队", "2026-11-30", "张三", "signin", 1, 100)
            count, amount = client.get_daily("888种田大队", "2026-11-30",
                                             "张三", "signin")
            assert (count, amount) == (1, 100)

        player = client.get_player("888种田大队", "张三")
        assert player.coins == 300

        with client.transaction():
            client.adjust_coins("888种田大队", "张三", 50, "test", None, TS)
            raise RuntimeError("rollback")

    except RuntimeError:
        pass
    try:
        player = client.get_player("888种田大队", "张三")
        assert player.coins == 300
    finally:
        client.close()
        server.shutdown()
        server.server_close()
        service.close()


def test_store_client_expire_proposals(tmp_path):
    client, server, service = build_client(tmp_path)
    try:
        client.upsert_player("群", "张三", TS)
        client.create_proposal("群", "李四", "张三", 100, TS)
        client.set_player_field("群", "张三", "last_signin_date", "2026-11-30")
        now = datetime(2026, 11, 30, 12, 20, tzinfo=TZ)
        result = client.expire_proposals("群", now, ttl_seconds=0,
                                         window_seconds=0)
        assert result["removed"] == 1
        assert result["refunded"][0]["amount"] == 100
        assert client.get_player("群", "张三").coins == 300
    finally:
        client.close()
        server.shutdown()
        server.server_close()
        service.close()
