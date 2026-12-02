"""数据服务客户端：方法与服务端 Store 的公开接口一一对应。

生产环境使用 HTTP；测试和本地模拟器可直接注入 LocalTransport，
与数据服务在同一进程内运行。
"""
from __future__ import annotations

import http.client
import json
import threading
from contextlib import contextmanager
from typing import Optional
from urllib.parse import urlparse

from .models import DivorceRequest, Player, Proposal, RedPacket
from .util import fmt_iso


class StoreError(RuntimeError):
    pass


class StoreAuthError(StoreError):
    pass


class StoreUnavailable(StoreError):
    pass


class StoreConflict(ValueError):
    pass


class _HttpTransport:
    def __init__(self, base_url: str, timeout: float = 10.0):
        parsed = urlparse(base_url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError(f"invalid database url: {base_url}")
        self.scheme = parsed.scheme
        self.host = parsed.hostname
        self.port = parsed.port or (443 if parsed.scheme == "https" else 80)
        self.prefix = parsed.path.rstrip("/")
        self.timeout = timeout
        self._local = threading.local()

    def _connection(self):
        conn = getattr(self._local, "conn", None)
        if conn is None:
            if self.scheme == "https":
                import ssl
                conn = http.client.HTTPSConnection(
                    self.host, self.port, timeout=self.timeout,
                    context=ssl.create_default_context())
            else:
                conn = http.client.HTTPConnection(
                    self.host, self.port, timeout=self.timeout)
            self._local.conn = conn
        return conn

    def _drop(self) -> None:
        conn = getattr(self._local, "conn", None)
        self._local.conn = None
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    def request(self, method: str, path: str, body: Optional[dict],
                token: str) -> tuple[int, dict]:
        headers = {"Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        if token:
            headers["Authorization"] = f"Bearer {token}"
        for attempt in (0, 1):
            try:
                conn = self._connection()
                conn.request(method, self.prefix + path, body=data,
                             headers=headers)
                response = conn.getresponse()
                raw = response.read()
                status = response.status
                break
            except (ConnectionError, OSError, http.client.HTTPException):
                self._drop()
                if attempt:
                    raise StoreUnavailable("database service unavailable")
        else:  # pragma: no cover
            raise StoreUnavailable("database service unavailable")
        payload = json.loads(raw.decode("utf-8")) if raw else {}
        return status, payload

    def close(self) -> None:
        self._drop()


_PLAYER_METHODS = {
    "upsert_player", "get_player", "find_player_ci", "resolve_player",
    "get_or_create_target",
}
_PROPOSAL_METHODS = {
    "get_proposal", "proposal_by_proposer", "latest_forceable",
    "latest_pending",
}
_RED_PACKET_METHODS = {"get_red_packet", "create_red_packet"}
_DIVORCE_METHODS = {"get_divorce_request", "divorce_request_by_requester"}
_TUPLE_LIST_METHODS = {
    "married_pairs", "coin_rank", "charm_rank",
    "gift_send_rank", "gift_recv_rank",
}


class StoreClient:
    def __init__(self, base_url: Optional[str] = None, token: str = "",
                 transport=None, debug_store=None, owned_service=None,
                 timeout: float = 10.0):
        if transport is None:
            if not base_url:
                raise ValueError("base_url or transport is required")
            transport = _HttpTransport(base_url, timeout)
        self._transport = transport
        self._token = token
        self._debug_store = debug_store
        self._owned_service = owned_service
        self._local = threading.local()

    def close(self) -> None:
        if self._owned_service is not None:
            self._owned_service.close()
            self._owned_service = None
        else:
            self._transport.close()

    @property
    def debug_conn(self):
        """仅嵌入式测试使用：直接访问底层 SQLite 连接。"""
        if self._debug_store is None:
            raise RuntimeError("debug_conn is only available for embedded storage")
        return self._debug_store._conn

    # ---------- transport ----------

    def _request(self, method: str, path: str,
                 body: Optional[dict] = None) -> dict:
        status, data = self._transport.request(method, path, body, self._token)
        if status < 400:
            return data
        message = data.get("error") or f"HTTP {status}"
        if status == 404:
            raise LookupError(message)
        if status == 400:
            raise ValueError(message)
        if status == 409:
            raise StoreConflict(message)
        if status in (401, 403):
            raise StoreAuthError(message)
        if status == 503:
            raise StoreUnavailable(message)
        raise StoreError(message)

    def _begin(self) -> str:
        return self._request("POST", "/api/v1/internal/tx", {})["tx_id"]

    def _commit(self, tx_id: str) -> None:
        self._request("POST", f"/api/v1/internal/tx/{tx_id}/commit", {})

    def _rollback(self, tx_id: str) -> None:
        self._request("POST", f"/api/v1/internal/tx/{tx_id}/rollback", {})

    @contextmanager
    def transaction(self):
        depth = getattr(self._local, "depth", 0)
        if depth == 0:
            self._local.tx_id = self._begin()
        self._local.depth = depth + 1
        try:
            yield self
        except BaseException:
            self._local.depth = depth
            if depth == 0:
                tx_id = self._local.tx_id
                self._local.tx_id = None
                try:
                    if tx_id:
                        self._rollback(tx_id)
                except Exception:
                    pass
            raise
        else:
            self._local.depth = depth
            if depth == 0:
                tx_id = self._local.tx_id
                self._local.tx_id = None
                if tx_id:
                    self._commit(tx_id)

    def _call(self, method: str, *args, **kwargs):
        body = {"method": method, "args": list(args), "kwargs": kwargs}
        tx_id = getattr(self._local, "tx_id", None)
        if tx_id:
            body["tx_id"] = tx_id
        result = self._request("POST", "/api/v1/internal/call", body)["result"]
        return self._convert(method, result)

    @staticmethod
    def _convert(method: str, value):
        if method in _PLAYER_METHODS:
            return Player(**value) if value is not None else None
        if method == "slaves":
            return [Player(**row) for row in value]
        if method in _PROPOSAL_METHODS:
            return Proposal(**value) if value is not None else None
        if method in _RED_PACKET_METHODS:
            return RedPacket(**value) if value is not None else None
        if method in _DIVORCE_METHODS:
            return DivorceRequest(**value) if value is not None else None
        if method == "effective_charm":
            return tuple(value)
        if method == "get_daily":
            return tuple(value)
        if method in _TUPLE_LIST_METHODS:
            return [tuple(row) for row in value]
        return value

    # ---------- players ----------

    def upsert_player(self, group: str, name: str, now_iso: str) -> Player:
        return self._call("upsert_player", group, name, now_iso)

    def get_player(self, group: str, name: str) -> Optional[Player]:
        return self._call("get_player", group, name)

    def find_player_ci(self, group: str, name: str) -> Optional[Player]:
        return self._call("find_player_ci", group, name)

    def resolve_player(self, group: str, name: str) -> Optional[Player]:
        return self._call("resolve_player", group, name)

    def match_player_prefix(self, group: str, text: str) -> Optional[str]:
        return self._call("match_player_prefix", group, text)

    def get_or_create_target(self, group: str, name: str, now_iso: str,
                             auto_create: bool) -> Optional[Player]:
        return self._call("get_or_create_target", group, name, now_iso,
                          auto_create)

    def update_charm(self, group: str, name: str, charm: float,
                     anchor_iso: str, reason: str = "update",
                     counterparty: Optional[str] = None) -> None:
        return self._call("update_charm", group, name, charm, anchor_iso,
                          reason, counterparty)

    def effective_charm(self, group: str, name: str,
                        now_iso: str) -> tuple[float, str]:
        return self._call("effective_charm", group, name, now_iso)

    def adjust_charm(self, group: str, name: str, delta: float, reason: str,
                     counterparty: Optional[str], ts_iso: str) -> float:
        return self._call("adjust_charm", group, name, delta, reason,
                          counterparty, ts_iso)

    def set_master(self, group: str, name: str, master: Optional[str],
                   ts_iso: str) -> None:
        return self._call("set_master", group, name, master, ts_iso)

    def list_players(self, group: str) -> list[dict]:
        return self._call("list_players", group)

    def married_pairs(self, group: str, limit: int) -> list[tuple]:
        return self._call("married_pairs", group, limit)

    def list_groups(self) -> list[str]:
        return self._call("list_groups")

    def admin_add_coins(self, group: str, name: str, amount: int,
                        ts_iso: str) -> int:
        return self._call("admin_add_coins", group, name, amount, ts_iso)

    def admin_set_coins(self, group: str, name: str, value: int,
                        ts_iso: str) -> int:
        return self._call("admin_set_coins", group, name, value, ts_iso)

    def admin_set_charm(self, group: str, name: str, value: float,
                        ts_iso: Optional[str] = None) -> None:
        return self._call("admin_set_charm", group, name, value, ts_iso)

    def admin_clear_master(self, group: str, name: str) -> None:
        return self._call("admin_clear_master", group, name)

    def admin_get_player(self, group: str, name: str) -> dict:
        return self._call("admin_get_player", group, name)

    def delete_player(self, group: str, name: str,
                      purge_history: bool = False) -> dict:
        return self._call("delete_player", group, name, purge_history)

    def delete_phantom_players(self, group: str,
                               purge_history: bool = False) -> int:
        return self._call("delete_phantom_players", group, purge_history)

    def clear_group_data(self, group: str, purge_history: bool = False) -> dict:
        return self._call("clear_group_data", group, purge_history)

    def slaves(self, group: str, master: str) -> list[Player]:
        return self._call("slaves", group, master)

    def slave_count(self, group: str, master: str) -> int:
        return self._call("slave_count", group, master)

    # ---------- economy ----------

    def adjust_coins(self, group: str, name: str, delta: int, reason: str,
                     counterparty: Optional[str], ts_iso: str) -> int:
        return self._call("adjust_coins", group, name, delta, reason,
                          counterparty, ts_iso)

    def coin_rank(self, group: str, limit: int) -> list[tuple]:
        return self._call("coin_rank", group, limit)

    def coin_rank_position(self, group: str, coins: int) -> int:
        return self._call("coin_rank_position", group, coins)

    def charm_rank(self, group: str, limit: int,
                   now_iso: Optional[str] = None) -> list[tuple]:
        return self._call("charm_rank", group, limit, now_iso)

    def charm_rank_position(self, group: str, charm: float) -> int:
        return self._call("charm_rank_position", group, charm)

    def rank(self, group: str, metric: str, limit: int,
             now_iso: Optional[str] = None, active_only: bool = True) -> list:
        return self._call("rank", group, metric, limit, now_iso, active_only)

    def ledger(self, group: Optional[str], name: Optional[str], kind: str,
               limit: int = 50, before_id: Optional[int] = None,
               since: Optional[str] = None, until: Optional[str] = None,
               actor_only: bool = False) -> list[dict]:
        return self._call("ledger", group, name, kind, limit, before_id,
                          since, until, actor_only)

    def ledger_summary(self, group: str, name: Optional[str], kind: str,
                       since: Optional[str] = None,
                       until: Optional[str] = None,
                       actor_only: bool = True) -> dict:
        return self._call("ledger_summary", group, name, kind, since, until,
                          actor_only)

    # ---------- daily counters ----------

    def incr_daily(self, group: str, date: str, name: str, action: str,
                   count: int = 1, amount: int = 0) -> None:
        return self._call("incr_daily", group, date, name, action,
                          count, amount)

    def get_daily(self, group: str, date: str, name: str,
                  action: str) -> tuple[int, int]:
        return self._call("get_daily", group, date, name, action)

    def set_player_field(self, group: str, name: str, field: str, value) -> None:
        return self._call("set_player_field", group, name, field, value)

    # ---------- red packets ----------

    def get_red_packet(self, group: str, date: str) -> Optional[RedPacket]:
        return self._call("get_red_packet", group, date)

    def create_red_packet(self, group: str, date: str, total: int, pieces: int,
                          scheduled_at: str, now_iso: str) -> Optional[RedPacket]:
        return self._call("create_red_packet", group, date, total, pieces,
                          scheduled_at, now_iso)

    def open_red_packet(self, packet_id: int, ts_iso: str) -> None:
        return self._call("open_red_packet", packet_id, ts_iso)

    def close_red_packet(self, packet_id: int) -> None:
        return self._call("close_red_packet", packet_id)

    def get_grab_amount(self, packet_id: int, name: str) -> Optional[int]:
        return self._call("get_grab_amount", packet_id, name)

    def take_red_packet(self, group: str, packet_id: int, name: str,
                        amount: int, ts_iso: str) -> int:
        return self._call("take_red_packet", group, packet_id, name,
                          amount, ts_iso)

    # ---------- marriage ----------

    def set_spouse(self, group: str, name: str, spouse: Optional[str],
                   ts_iso: str, paid: int = 0) -> None:
        return self._call("set_spouse", group, name, spouse, ts_iso, paid)

    def get_proposal(self, group: str, target: str) -> Optional[Proposal]:
        return self._call("get_proposal", group, target)

    def proposal_by_proposer(self, group: str,
                             proposer: str) -> Optional[Proposal]:
        return self._call("proposal_by_proposer", group, proposer)

    def latest_forceable(self, group: str,
                         cutoff_iso: str) -> Optional[Proposal]:
        return self._call("latest_forceable", group, cutoff_iso)

    def latest_pending(self, group: str) -> Optional[Proposal]:
        return self._call("latest_pending", group)

    def create_proposal(self, group: str, target: str, proposer: str,
                        bride_price: int, ts_iso: str) -> None:
        return self._call("create_proposal", group, target, proposer,
                          bride_price, ts_iso)

    def replace_proposal(self, group: str, target: str, proposer: str,
                         bride_price: int, ts_iso: str) -> None:
        return self._call("replace_proposal", group, target, proposer,
                          bride_price, ts_iso)

    def mark_rejected(self, group: str, target: str, ts_iso: str) -> None:
        return self._call("mark_rejected", group, target, ts_iso)

    def drop_proposal(self, group: str, target: str) -> None:
        return self._call("drop_proposal", group, target)

    def get_divorce_request(self, group: str,
                            target: str) -> Optional[DivorceRequest]:
        return self._call("get_divorce_request", group, target)

    def divorce_request_by_requester(self, group: str,
                                     requester: str) -> Optional[DivorceRequest]:
        return self._call("divorce_request_by_requester", group, requester)

    def create_divorce_request(self, group: str, target: str, requester: str,
                               ts_iso: str) -> None:
        return self._call("create_divorce_request", group, target,
                          requester, ts_iso)

    def drop_divorce_request(self, group: str, target: str) -> None:
        return self._call("drop_divorce_request", group, target)

    def drop_divorce_requests_between(self, group: str, a: str, b: str) -> None:
        return self._call("drop_divorce_requests_between", group, a, b)

    def expire_divorce_requests(self, group: str, now, ttl_seconds: float) -> int:
        return self._call("expire_divorce_requests", group, fmt_iso(now),
                          ttl_seconds)

    def expire_proposals(self, group: str, now, ttl_seconds: float,
                         window_seconds: float) -> dict:
        return self._call("expire_proposals", group, fmt_iso(now),
                          ttl_seconds, window_seconds)

    # ---------- gifts ----------

    def insert_gift_event(self, group: str, ts_iso: str, sender: str,
                          receiver: str, gift_id: str, gift_name: str,
                          count: int, cost: int, charm_gain: float) -> None:
        return self._call("insert_gift_event", group, ts_iso, sender,
                          receiver, gift_id, gift_name, count, cost, charm_gain)

    def gift_send_rank(self, group: str, since_iso: str,
                       limit: int) -> list[tuple]:
        return self._call("gift_send_rank", group, since_iso, limit)

    def gift_recv_rank(self, group: str, since_iso: str,
                       limit: int) -> list[tuple]:
        return self._call("gift_recv_rank", group, since_iso, limit)

    # ---------- settings ----------

    def settings(self) -> dict:
        return self._call("settings")
