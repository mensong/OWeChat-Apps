"""业务层：公共经济 API、内部 RPC 与事务会话。"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import math
import re
import sqlite3
import threading
import time
import uuid
from dataclasses import asdict, is_dataclass
from datetime import datetime
from typing import Optional
from urllib.parse import parse_qs, urlparse

from .config import AppAccount
from .errors import (BadRequest, Conflict, Forbidden, NotFound,
                     ServiceError, StockError, Unauthorized)
from .store import Store
from .util import fmt_iso, normalize_name, normalize_title, parse_iso

log = logging.getLogger("handwechat_database")

_RPC_METHODS = {
    # players
    "ensure_player", "upsert_player", "get_player", "find_player_ci",
    "resolve_player", "match_player_prefix", "get_or_create_target",
    "update_charm", "effective_charm", "adjust_charm", "set_master",
    "list_players", "married_pairs", "list_groups",
    "admin_add_coins", "admin_set_coins", "admin_set_charm",
    "admin_clear_master", "admin_get_player",
    "delete_player", "delete_phantom_players", "clear_group_data",
    "slaves", "slave_count",
    # economy
    "adjust_coins", "coin_rank", "coin_rank_position",
    "charm_rank", "charm_rank_position", "rank", "ledger", "ledger_summary",
    # daily counters
    "incr_daily", "get_daily", "set_player_field",
    # red packets
    "get_red_packet", "create_red_packet", "open_red_packet",
    "close_red_packet", "get_grab_amount", "take_red_packet",
    # marriage
    "set_spouse", "get_proposal", "proposal_by_proposer", "latest_forceable",
    "latest_pending", "create_proposal", "replace_proposal", "mark_rejected",
    "drop_proposal",
    "get_divorce_request", "divorce_request_by_requester",
    "create_divorce_request", "drop_divorce_request",
    "drop_divorce_requests_between", "expire_divorce_requests",
    "expire_proposals",
    # gifts
    "insert_gift_event", "gift_send_rank", "gift_recv_rank",
    # settings / stats
    "settings", "stats",
}

_ADMIN_RPC_METHODS = {
    "admin_add_coins", "admin_set_coins", "admin_set_charm",
    "admin_clear_master", "admin_get_player",
    "delete_player", "delete_phantom_players", "clear_group_data",
}


def _jsonable(value):
    if is_dataclass(value) and not isinstance(value, type):
        return asdict(value)
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    return value


def _now_iso() -> str:
    return fmt_iso(datetime.now().astimezone())


def _parse_ts(raw) -> str:
    if raw is None or raw == "":
        return _now_iso()
    if not isinstance(raw, str):
        raise BadRequest("ts must be an ISO datetime string")
    # 查询串里的 "+" 会被 parse_qs 解成空格，这里还原时区偏移。
    raw = re.sub(r" (\d{2}:?\d{2})$", r"+\1", raw)
    try:
        dt = parse_iso(raw)
    except ValueError:
        raise BadRequest(f"invalid ts: {raw}")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.now().astimezone().tzinfo)
    return fmt_iso(dt)


def _optional_ts(raw, field: str = "ts") -> Optional[str]:
    if raw is None or raw == "":
        return None
    try:
        return _parse_ts(raw)
    except BadRequest:
        raise BadRequest(f"invalid {field}: {raw}")


def _str_field(body: dict, key: str, *, required: bool = True,
               max_len: int = 200) -> Optional[str]:
    value = body.get(key)
    if value is None:
        if required:
            raise BadRequest(f"{key} is required")
        return None
    if not isinstance(value, str) or not value.strip():
        raise BadRequest(f"{key} must be a non-empty string")
    value = value.strip()
    if len(value) > max_len:
        raise BadRequest(f"{key} is too long (max {max_len})")
    return value


def _int_field(body: dict, key: str, *, default=None, minimum=None,
               maximum=None) -> Optional[int]:
    value = body.get(key, default)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise BadRequest(f"{key} must be an integer")
    if minimum is not None and value < minimum:
        raise BadRequest(f"{key} must be >= {minimum}")
    if maximum is not None and value > maximum:
        raise BadRequest(f"{key} must be <= {maximum}")
    return value


def _num_field(body: dict, key: str, *, default=None) -> Optional[float]:
    value = body.get(key, default)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BadRequest(f"{key} must be a number")
    value = float(value)
    if not math.isfinite(value):
        raise BadRequest(f"{key} must be a finite number")
    return value


def _idem_key(body: dict, *, required: bool = False) -> Optional[str]:
    value = body.get("idempotency_key")
    if value is None:
        if required:
            raise BadRequest("idempotency_key is required")
        return None
    if not isinstance(value, str) or not value.strip():
        raise BadRequest("idempotency_key must be a non-empty string")
    value = value.strip()
    if len(value) > 128:
        raise BadRequest("idempotency_key is too long (max 128)")
    return value


def _request_hash(body: dict, ignore: tuple[str, ...] = ()) -> str:
    payload = {k: v for k, v in body.items() if k not in ignore}
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                     separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


COMPANY_MIN_CAPITAL_CENTS = 50000
COMPANY_MAX_CAPITAL_CENTS = 1000000
COMPANY_BURN_CENTS = 20000


def _company_theoretical_price(cash_after: int, total_shares: int,
                               recent_profits: list[int],
                               seed_text: str) -> int:
    """按方案公式计算公司股价（整数分），不含涨跌停。"""
    total_shares = max(1, int(total_shares))
    book_cents = max(0, int(cash_after)) // total_shares
    if recent_profits:
        eps_cents = sum(int(p) // total_shares
                        for p in recent_profits) // len(recent_profits)
    else:
        eps_cents = 0
    premium_milli = max(500, min(2000, 1000 + eps_cents * 100))
    digest = hashlib.sha256(seed_text.encode("utf-8")).hexdigest()
    mood_milli = 900 + int(digest[:8], 16) % 201
    price = book_cents * premium_milli * mood_milli // 1_000_000
    return max(1, price)


def _limit_company_price(raw_price: int, prev_price: int, day_open: int,
                         hourly: bool) -> int:
    """小时结算 ±2%，同时受当日开盘价 ±20% 限制；按日结算只受 ±20%。"""
    price = max(1, int(raw_price))
    prev = max(1, int(prev_price))
    if hourly:
        low = max(1, prev * 98 // 100)
        high = max(1, prev * 102 // 100)
        price = max(low, min(high, price))
    low = max(1, int(day_open) * 80 // 100)
    high = max(1, int(day_open) * 120 // 100)
    return max(low, min(high, price))


def _today_iso() -> str:
    return datetime.now().astimezone().date().isoformat()


_PERIOD_RE = re.compile(r"^\d{4}-\d{2}-\d{2}(-\d{2})?$")


def _parse_period(value) -> str:
    """校验结算周期：YYYY-MM-DD 或 YYYY-MM-DD-HH。"""
    if not isinstance(value, str) or not _PERIOD_RE.match(value):
        raise BadRequest("period must be YYYY-MM-DD or YYYY-MM-DD-HH")
    try:
        datetime.strptime(value[:10], "%Y-%m-%d")
    except ValueError:
        raise BadRequest("invalid period date")
    if len(value) == 13:
        hour = int(value[11:13])
        if not 0 <= hour <= 23:
            raise BadRequest("period hour must be 00..23")
    return value


class TxSession:
    def __init__(self, session_id: str, store: Store):
        self.id = session_id
        self.store = store
        self.lock = threading.RLock()
        self.last_used = time.monotonic()

    def touch(self) -> None:
        self.last_used = time.monotonic()

    def close(self, commit: bool) -> None:
        try:
            if commit:
                self.store.commit_session()
            else:
                self.store.rollback_session()
        finally:
            self.store.close()


class DatabaseService:
    def __init__(self, store: Store, apps: list[AppAccount],
                 tx_idle_seconds: float = 15.0):
        self.store = store
        self.apps = list(apps)
        self.tx_idle_seconds = float(tx_idle_seconds)
        self._txs: dict[str, TxSession] = {}
        self._tx_lock = threading.Lock()

    def close(self) -> None:
        with self._tx_lock:
            sessions = list(self._txs.values())
            self._txs.clear()
        for session in sessions:
            session.close(commit=False)
        self.store.close()

    # ---------- auth ----------

    def _authenticate(self, token: Optional[str]) -> AppAccount:
        if not token:
            raise Unauthorized("missing bearer token")
        for app in self.apps:
            if hmac.compare_digest(app.token, token):
                return app
        raise Unauthorized("invalid token")

    @staticmethod
    def _require_scope(app: AppAccount, *scopes: str) -> None:
        if not app.scopes.intersection(scopes):
            raise Forbidden(f"app {app.id} lacks required scope")

    # ---------- tx sessions ----------

    def _reap_expired(self) -> None:
        deadline = time.monotonic() - self.tx_idle_seconds
        with self._tx_lock:
            expired = [sid for sid, s in self._txs.items()
                       if s.last_used < deadline]
        for sid in expired:
            self._drop_tx(sid, commit=False)

    def _drop_tx(self, session_id: str, commit: bool) -> Optional[TxSession]:
        with self._tx_lock:
            session = self._txs.pop(session_id, None)
        if session is not None:
            with session.lock:
                session.close(commit=commit)
            log.info("tx %s closed (commit=%s)", session_id, commit)
        return session

    def begin_tx(self) -> str:
        self._reap_expired()
        session_id = uuid.uuid4().hex
        store = Store(self.store.db_path,
                      busy_timeout_ms=self.store.busy_timeout_ms,
                      init=False)
        store.begin_session()
        session = TxSession(session_id, store)
        with self._tx_lock:
            self._txs[session_id] = session
        log.info("tx %s opened", session_id)
        return session_id

    # ---------- request routing ----------

    def handle_request(self, method: str, raw_path: str,
                       body: Optional[dict] = None,
                       token: Optional[str] = None) -> tuple[int, dict]:
        parsed = urlparse(raw_path)
        path = parsed.path.rstrip("/") or "/"
        query = {k: v[-1] for k, v in parse_qs(parsed.query).items()}
        try:
            if path == "/health":
                return 200, {"status": "ok", **self.store.stats()}
            app = self._authenticate(token)
            return self._route(method, path, query, body or {}, app)
        except ServiceError as exc:
            return exc.status, exc.to_dict()
        except LookupError as exc:
            return 404, {"error": str(exc), "code": "not_found"}
        except sqlite3.IntegrityError as exc:
            return 409, {"error": str(exc), "code": "conflict"}
        except sqlite3.OperationalError as exc:
            message = str(exc)
            if "locked" in message.lower() or "busy" in message.lower():
                return 503, {"error": message, "code": "service_unavailable"}
            log.exception("sqlite error: %s %s", method, path)
            return 500, {"error": message, "code": "internal_error"}
        except ValueError as exc:
            return 400, {"error": str(exc), "code": "bad_request"}
        except Exception:
            log.exception("unhandled error: %s %s", method, path)
            return 500, {"error": "internal error", "code": "internal_error"}

    def _route(self, method: str, path: str, query: dict, body: dict,
               app: AppAccount) -> tuple[int, dict]:
        if path == "/api/v1/players" and method == "GET":
            self._require_scope(app, "economy", "admin")
            return 200, self._public_players(query)
        if path == "/api/v1/players/ensure" and method == "POST":
            self._require_scope(app, "economy", "admin")
            return 200, self._public_ensure(app, body)
        if path == "/api/v1/coins/adjust" and method == "POST":
            self._require_scope(app, "economy", "admin")
            return 200, self._public_adjust_coins(app, body)
        if path == "/api/v1/charm/adjust" and method == "POST":
            self._require_scope(app, "economy", "admin")
            return 200, self._public_adjust_charm(app, body)
        if path == "/api/v1/rewards" and method == "POST":
            self._require_scope(app, "economy", "admin")
            return 200, self._public_rewards(app, body)
        if path == "/api/v1/transfers" and method == "POST":
            self._require_scope(app, "economy", "admin")
            return 200, self._public_transfer(app, body)
        if path == "/api/v1/ranks" and method == "GET":
            self._require_scope(app, "economy", "admin")
            return 200, self._public_ranks(query)
        if path == "/api/v1/ledger/summary" and method == "GET":
            self._require_scope(app, "economy", "admin")
            return 200, self._public_ledger_summary(query)
        if path == "/api/v1/ledger" and method == "GET":
            self._require_scope(app, "economy", "admin")
            return 200, self._public_ledger(query)

        if path == "/api/v1/stock/accounts/ensure" and method == "POST":
            self._require_scope(app, "stock", "admin")
            return self._stock_result(lambda: self._stock_ensure(app, body))
        if path == "/api/v1/stock/accounts" and method == "GET":
            self._require_scope(app, "stock", "admin")
            return self._stock_result(lambda: self._stock_accounts(
                app, query))
        if path == "/api/v1/stock/trades" and method == "POST":
            self._require_scope(app, "stock", "admin")
            return self._stock_result(lambda: self._stock_trade(app, body))
        if path == "/api/v1/stock/ranks/snapshot" and method == "POST":
            self._require_scope(app, "stock", "admin")
            return self._stock_result(lambda: self._stock_rank_snapshot(
                app, body))
        if path == "/api/v1/stock/ranks" and method == "GET":
            self._require_scope(app, "stock", "admin")
            return self._stock_result(lambda: self._stock_ranks(query))
        if path == "/api/v1/companies" and method == "POST":
            self._require_scope(app, "stock", "admin")
            return self._stock_result(lambda: self._company_create(app, body))
        if path == "/api/v1/companies" and method == "GET":
            self._require_scope(app, "stock", "admin")
            return self._stock_result(lambda: self._company_list(query))
        if path == "/api/v1/companies/prices" and method == "POST":
            self._require_scope(app, "stock", "admin")
            return self._stock_result(lambda: self._company_prices(app, body))
        if path.startswith("/api/v1/companies/"):
            parts = path.split("/")
            if len(parts) in (5, 6):
                code = parts[4].upper()
                if len(parts) == 6 and parts[5] == "settle" \
                        and method == "POST":
                    self._require_scope(app, "stock", "admin")
                    return self._stock_result(
                        lambda: self._company_settle(app, code, body))
                if len(parts) == 6 and parts[5] == "delist" \
                        and method == "POST":
                    self._require_scope(app, "stock", "admin")
                    return self._stock_result(
                        lambda: self._company_delist(app, code, body))
                if len(parts) == 5 and method == "GET":
                    self._require_scope(app, "stock", "admin")
                    return self._stock_result(
                        lambda: self._company_detail(app, code, query))

        if path == "/api/v1/internal/tx" and method == "POST":
            self._require_scope(app, "game", "admin")
            return 200, {"tx_id": self.begin_tx()}
        if path == "/api/v1/internal/call" and method == "POST":
            self._require_scope(app, "game", "admin")
            return 200, self._internal_call(app, body)
        if path.startswith("/api/v1/internal/tx/"):
            self._require_scope(app, "game", "admin")
            parts = path.split("/")
            # /api/v1/internal/tx/<id>/commit | rollback
            if len(parts) == 7 and parts[6] in ("commit", "rollback"):
                session_id = parts[5]
                if parts[6] == "commit":
                    if self._drop_tx(session_id, commit=True) is None:
                        raise Conflict("transaction not found or expired")
                else:
                    self._drop_tx(session_id, commit=False)
                return 200, {"tx_id": session_id, "status": parts[6]}

        if path == "/api/v1/admin/settings":
            self._require_scope(app, "admin")
            if method == "GET":
                return 200, self.store.settings()
            if method in ("PUT", "POST"):
                return 200, self.store.update_settings(body)
        if path == "/api/v1/admin/players" and method == "POST":
            self._require_scope(app, "admin")
            return 200, self._admin_players(body)

        raise NotFound(f"no route: {method} {path}")

    # ---------- public API ----------

    @staticmethod
    def _group_name(data: dict) -> tuple[str, str]:
        group = normalize_title(data.get("group") if isinstance(data, dict) else None)
        name = normalize_name(data.get("name") if isinstance(data, dict) else None)
        if not group:
            raise BadRequest("group is required")
        if not name:
            raise BadRequest("name is required")
        if len(name) > 100:
            raise BadRequest("name is too long")
        return group, name

    def _player_view(self, player, group: str, now_iso: str) -> dict:
        charm, anchor = self.store.effective_charm(group, player.name, now_iso)
        data = asdict(player)
        data["charm"] = charm
        data["charm_anchor"] = anchor
        return data

    def _public_players(self, query: dict) -> dict:
        group = normalize_title(query.get("group"))
        if not group:
            raise BadRequest("group is required")
        now = _parse_ts(query.get("now"))
        name = normalize_name(query.get("name"))
        if name:
            player = self.store.get_player(group, name)
            if player is None:
                raise NotFound(f"player not found: {name}")
            return {"player": self._player_view(player, group, now)}
        players = []
        for row in self.store.list_players(group):
            player = self.store.get_player(group, row["name"])
            if player is not None:
                players.append(self._player_view(player, group, now))
        return {"group": group, "players": players}

    def _public_ensure(self, app: AppAccount, body: dict) -> dict:
        group, name = self._group_name(body)
        ts = _parse_ts(body.get("ts"))
        player = self.store.ensure_player(group, name, ts)
        return {"player": self._player_view(player, group, ts)}

    def _public_adjust_coins(self, app: AppAccount, body: dict) -> dict:
        group, name = self._group_name(body)
        delta = _int_field(body, "delta")
        if delta is None or delta == 0:
            raise BadRequest("delta must be a non-zero integer")
        reason = _str_field(body, "reason", max_len=50)
        counterparty = _str_field(body, "counterparty", required=False)
        key = _idem_key(body)
        ts = _parse_ts(body.get("ts"))
        if self.store.get_player(group, name) is None:
            raise NotFound(f"player not found: {name}")
        balance = self.store.adjust_coins(
            group, name, delta, reason, counterparty, ts,
            app_id=app.id, idempotency_key=key)
        return {"group": group, "name": name, "delta": delta,
                "coins": balance, "reason": reason}

    def _public_adjust_charm(self, app: AppAccount, body: dict) -> dict:
        group, name = self._group_name(body)
        delta = _num_field(body, "delta")
        if delta is None or delta == 0:
            raise BadRequest("delta must be a non-zero number")
        reason = _str_field(body, "reason", max_len=50)
        counterparty = _str_field(body, "counterparty", required=False)
        key = _idem_key(body)
        ts = _parse_ts(body.get("ts"))
        if self.store.get_player(group, name) is None:
            raise NotFound(f"player not found: {name}")
        charm = self.store.adjust_charm(
            group, name, delta, reason, counterparty, ts,
            app_id=app.id, idempotency_key=key)
        return {"group": group, "name": name, "delta": delta,
                "charm": charm, "reason": reason}

    def _public_rewards(self, app: AppAccount, body: dict) -> dict:
        group, name = self._group_name(body)
        coins = _int_field(body, "coins", default=0)
        charm = _num_field(body, "charm", default=0.0)
        if coins == 0 and charm == 0:
            raise BadRequest("coins or charm must be non-zero")
        reason = _str_field(body, "reason", max_len=50)
        key = _idem_key(body, required=True)
        ts = _parse_ts(body.get("ts"))
        req_hash = _request_hash(body)

        with self.store.transaction():
            found = self.store.get_idempotent(app.id, key)
            if found is not None:
                if found["request_hash"] != req_hash:
                    raise Conflict(
                        "idempotency_key reused with a different payload")
                return json.loads(found["response_json"])
            self.store.ensure_player(group, name, ts)
            new_coins = self.store.adjust_coins(
                group, name, coins, reason, None, ts, app_id=app.id)
            if charm:
                new_charm = self.store.adjust_charm(
                    group, name, charm, reason, None, ts, app_id=app.id)
            else:
                new_charm, _anchor = self.store.effective_charm(group, name, ts)
            response = {
                "group": group, "name": name,
                "coins": new_coins, "charm": new_charm,
                "coins_delta": coins, "charm_delta": charm,
                "reason": reason,
            }
            self.store.put_idempotent(
                app.id, key, "rewards", req_hash, response, ts)
        return response

    def _public_transfer(self, app: AppAccount, body: dict) -> dict:
        group = normalize_title(body.get("group"))
        if not group:
            raise BadRequest("group is required")
        source = normalize_name(body.get("from"))
        target = normalize_name(body.get("to"))
        if not source or not target:
            raise BadRequest("from and to are required")
        if source == target:
            raise BadRequest("from and to must differ")
        amount = _int_field(body, "amount", minimum=1)
        reason = _str_field(body, "reason", max_len=50)
        key = _idem_key(body)
        ts = _parse_ts(body.get("ts"))
        req_hash = _request_hash(body)

        with self.store.transaction():
            if key:
                found = self.store.get_idempotent(app.id, key)
                if found is not None:
                    if found["request_hash"] != req_hash:
                        raise Conflict(
                            "idempotency_key reused with a different payload")
                    return json.loads(found["response_json"])
            payer = self.store.get_player(group, source)
            if payer is None:
                raise NotFound(f"player not found: {source}")
            self.store.ensure_player(group, target, ts)
            from_balance = self.store.adjust_coins(
                group, source, -amount, reason, target, ts, app_id=app.id)
            to_balance = self.store.adjust_coins(
                group, target, amount, reason, source, ts, app_id=app.id)
            response = {
                "group": group, "from": source, "to": target,
                "amount": amount, "reason": reason,
                "from_coins": from_balance, "to_coins": to_balance,
            }
            if key:
                self.store.put_idempotent(
                    app.id, key, "transfer", req_hash, response, ts)
        return response

    def _public_ranks(self, query: dict) -> dict:
        group = normalize_title(query.get("group"))
        if not group:
            raise BadRequest("group is required")
        metric = query.get("metric") or "coins"
        if metric not in ("coins", "charm"):
            raise BadRequest("metric must be coins or charm")
        try:
            limit = int(query.get("limit", 10))
        except (TypeError, ValueError):
            raise BadRequest("limit must be an integer")
        if not 1 <= limit <= 100:
            raise BadRequest("limit must be in 1..100")
        active_only = str(query.get("active_only", "true")).lower() \
            not in ("0", "false", "no")
        now = _parse_ts(query.get("now"))
        entries = self.store.rank(group, metric, limit, now, active_only)
        return {"group": group, "metric": metric,
                "entries": [{"name": n, "value": v} for n, v in entries]}

    def _public_ledger(self, query: dict) -> dict:
        group = normalize_title(query.get("group")) or None
        name = normalize_name(query.get("name")) or None
        kind = query.get("kind", "coins")
        if kind not in ("coins", "charm"):
            raise BadRequest("kind must be coins or charm")
        try:
            limit = int(query.get("limit", 50))
            before_id = int(query["before_id"]) if query.get("before_id") else None
        except (TypeError, ValueError):
            raise BadRequest("limit / before_id must be integers")
        if not 1 <= limit <= 200:
            raise BadRequest("limit must be in 1..200")
        since = _optional_ts(query.get("since"), "since")
        until = _optional_ts(query.get("until"), "until")
        actor_only = str(query.get("actor_only", "false")).lower() \
            not in ("0", "false", "no")
        rows = self.store.ledger(group, name, kind, limit, before_id,
                                 since, until, actor_only)
        return {"entries": rows, "since": since, "until": until,
                "actor_only": actor_only}

    def _public_ledger_summary(self, query: dict) -> dict:
        group = normalize_title(query.get("group"))
        if not group:
            raise BadRequest("group is required")
        name = normalize_name(query.get("name")) or None
        kind = query.get("kind", "coins")
        if kind not in ("coins", "charm"):
            raise BadRequest("kind must be coins or charm")
        since = _optional_ts(query.get("since"), "since")
        until = _optional_ts(query.get("until"), "until")
        actor_only = str(query.get("actor_only", "true")).lower() \
            not in ("0", "false", "no")
        data = self.store.ledger_summary(group, name, kind, since, until,
                                         actor_only)
        data.update({"group": group, "name": name, "kind": kind,
                     "since": since, "until": until,
                     "actor_only": actor_only})
        return data

    # ---------- stock / companies ----------

    @staticmethod
    def _stock_result(fn):
        try:
            return 200, {"ok": True, **fn()}
        except StockError as exc:
            return exc.status, {"ok": False, "error_code": exc.error_code,
                                "message": exc.message}
        except Conflict as exc:
            return 409, {"ok": False, "error_code": "IDEMPOTENCY_CONFLICT",
                         "message": exc.message}
        except BadRequest as exc:
            return 400, {"ok": False, "error_code": "INVALID_REQUEST",
                         "message": exc.message}
        except LookupError as exc:
            return 404, {"ok": False, "error_code": "UNKNOWN_CODE",
                         "message": str(exc)}
        except ValueError as exc:
            return 400, {"ok": False, "error_code": "INVALID_REQUEST",
                         "message": str(exc)}

    @staticmethod
    def _stock_group(body: dict) -> str:
        group = normalize_title(body.get("group"))
        if not group:
            raise BadRequest("group is required")
        return group

    def _stock_account_view(self, app: AppAccount, group: str, name: str,
                            ts: str) -> dict:
        player = self.store.get_player(group, name)
        if player is None:
            raise LookupError(f"player not found: {name}")
        view = self._player_view(player, group, ts)
        cents = int(view.get("coin_cents") or 0)
        welcome_key = f"stock:welcome:{group}:{name}"
        return {
            "player": view,
            "positions": self.store.list_stock_positions(group, name),
            "welcome_granted": self.store.has_coin_ledger_key(
                app.id, welcome_key),
            "coin_rank": self.store.stock_coin_rank_position(group, cents),
            "trades_today": self.store.count_stock_trades(
                group, name, ts[:10] or _today_iso()),
        }

    def _stock_ensure(self, app: AppAccount, body: dict) -> dict:
        group = self._stock_group(body)
        name = normalize_name(body.get("name"))
        if not name:
            raise BadRequest("name is required")
        ts = _parse_ts(body.get("ts"))
        self.store.ensure_player(group, name, ts)
        return self._stock_account_view(app, group, name, ts)

    def _stock_accounts(self, app: AppAccount, query: dict) -> dict:
        group = normalize_title(query.get("group"))
        if not group:
            raise BadRequest("group is required")
        ts = _parse_ts(query.get("now"))
        name = normalize_name(query.get("name"))
        if name:
            return self._stock_account_view(app, group, name, ts)
        accounts = self.store.list_group_stock_accounts(group)
        for row in accounts:
            row["coin_rank"] = self.store.stock_coin_rank_position(
                group, row["coin_cents"])
        return {"group": group, "accounts": accounts}

    def _stock_trade(self, app: AppAccount, body: dict) -> dict:
        group = self._stock_group(body)
        name = normalize_name(body.get("name"))
        if not name:
            raise BadRequest("name is required")
        code = _str_field(body, "code", max_len=32).upper()
        side = body.get("side")
        if side not in ("buy", "sell"):
            raise BadRequest("side must be buy or sell")
        qty = _int_field(body, "qty")
        if qty is None or qty < 1:
            raise StockError("INVALID_QTY", "数量非法")
        price_cents = _int_field(body, "price_cents", minimum=1)
        if price_cents is None:
            raise BadRequest("price_cents must be a positive integer")
        dispatch_id = _str_field(body, "dispatch_id", required=False,
                                 max_len=80)
        impact_cents = _int_field(body, "impact_cents", minimum=0)
        owner_impact_cents = _int_field(
            body, "owner_impact_cents", minimum=0)
        key = _idem_key(body, required=True)
        ts = _parse_ts(body.get("ts"))
        if self.store.get_player(group, name) is None:
            raise StockError("UNKNOWN_PLAYER", "请先发送「开始炒股」开户")

        with self.store.transaction():
            found = self.store.get_stock_idempotent(key)
            req_hash = _request_hash(body, ignore=("ts",))
            if found is not None:
                if found["request_hash"] != req_hash:
                    raise Conflict(
                        "idempotency_key reused with a different payload")
                return json.loads(found["response_json"])
            if self.store.get_company(group, code) is not None:
                result = self.store.apply_stock_trade(
                    group, name, code, side, qty, price_cents, dispatch_id,
                    ts, app.id, company_code=code,
                    impact_cents=impact_cents,
                    owner_impact_cents=owner_impact_cents)
            elif re.match(r"^C\d{3,}$", code):
                raise StockError("UNKNOWN_CODE", "公司不存在", status=404)
            else:
                result = self.store.apply_stock_trade(
                    group, name, code, side, qty, price_cents, dispatch_id,
                    ts, app.id)
            self.store.put_stock_idempotent(
                key, app.id, req_hash, result, ts)
        return result

    def _stock_rank_snapshot(self, app: AppAccount, body: dict) -> dict:
        group = self._stock_group(body)
        rows = body.get("rows")
        if not isinstance(rows, list) or not rows:
            raise BadRequest("rows must be a non-empty list")
        if len(rows) > 500:
            raise BadRequest("rows is too long (max 500)")
        clean: list[dict] = []
        for row in rows:
            if not isinstance(row, dict):
                raise BadRequest("rows items must be objects")
            name = normalize_name(row.get("name"))
            total = _int_field(row, "total_cents", minimum=0)
            if not name or total is None:
                raise BadRequest("row requires name and total_cents")
            clean.append({"name": name, "total_cents": total})
        ts = _parse_ts(body.get("ts"))
        saved = self.store.save_stock_rank_snapshot(group, clean, ts)
        return {"group": group, "saved": saved}

    def _stock_ranks(self, query: dict) -> dict:
        group = normalize_title(query.get("group"))
        if not group:
            raise BadRequest("group is required")
        try:
            limit = int(query.get("limit", 10))
        except (TypeError, ValueError):
            raise BadRequest("limit must be an integer")
        if not 1 <= limit <= 100:
            raise BadRequest("limit must be in 1..100")
        entries = []
        for index, row in enumerate(self.store.stock_ranks(group, limit), 1):
            entries.append({"rank": index, "name": row["name"],
                            "total_cents": row["total_cents"],
                            "captured_at": row["captured_at"]})
        return {"group": group, "entries": entries}

    def _company_view(self, company: dict) -> dict:
        data = dict(company)
        data["market_cap_cents"] = (
            int(company["price_cents"]) * int(company["total_shares"]))
        data["shareholders"] = self.store.list_company_shareholders(
            company["group_key"], company["code"])
        data["recent_results"] = self.store.recent_company_results(
            company["group_key"], company["code"], 6)
        return data

    def _company_create(self, app: AppAccount, body: dict) -> dict:
        group = self._stock_group(body)
        owner = normalize_name(body.get("owner"))
        if not owner:
            raise BadRequest("owner is required")
        name = _str_field(body, "name", max_len=16)
        capital_coins = _int_field(body, "capital_coins", default=500)
        if capital_coins is None \
                or not 500 <= capital_coins <= 10000:
            raise StockError(
                "INVALID_CAPITAL", "注册资金需在 500~10000 金币")
        key = _idem_key(body, required=True)
        ts = _parse_ts(body.get("ts"))
        capital_cents = capital_coins * 100
        with self.store.transaction():
            found = self.store.get_stock_idempotent(key)
            req_hash = _request_hash(body, ignore=("ts",))
            if found is not None:
                if found["request_hash"] != req_hash:
                    raise Conflict(
                        "idempotency_key reused with a different payload")
                return json.loads(found["response_json"])
            company = self.store.create_company(
                group, owner, name, capital_cents,
                capital_cents - COMPANY_BURN_CENTS, ts, app.id)
            response = {"company": self._company_view(company)}
            self.store.put_stock_idempotent(key, app.id, req_hash,
                                            response, ts)
        return response

    def _company_list(self, query: dict) -> dict:
        group = normalize_title(query.get("group"))
        if not group:
            raise BadRequest("group is required")
        active_only = str(query.get("active_only", "false")).lower() \
            not in ("0", "false", "no")
        companies = [self._company_view(c) for c in
                     self.store.list_companies(group, active_only)]
        return {"group": group, "companies": companies}

    def _company_prices(self, app: AppAccount, body: dict) -> dict:
        group = self._stock_group(body)
        rows = body.get("prices")
        if not isinstance(rows, list) or not rows:
            raise BadRequest("prices must be a non-empty list")
        if len(rows) > 500:
            raise BadRequest("prices is too long (max 500)")
        clean = []
        for row in rows:
            if not isinstance(row, dict):
                raise BadRequest("prices items must be objects")
            code = _str_field(row, "code", max_len=16).upper()
            price = _int_field(row, "price_cents", minimum=1)
            if price is None:
                raise BadRequest("price_cents is required")
            clean.append({"code": code, "price_cents": price})
        ts = _parse_ts(body.get("ts"))
        updated = self.store.update_company_prices(group, clean, ts)
        return {"group": group, "updated": updated}

    def _company_get(self, group: str, code: str) -> dict:
        company = self.store.get_company(group, code)
        if company is None:
            raise StockError("UNKNOWN_CODE", "公司不存在", status=404)
        return company

    def _company_detail(self, app: AppAccount, code: str,
                        query: dict) -> dict:
        group = normalize_title(query.get("group"))
        if not group:
            raise BadRequest("group is required")
        return {"company": self._company_view(
            self._company_get(group, code))}

    def _company_delist(self, app: AppAccount, code: str,
                        body: dict) -> dict:
        group = self._stock_group(body)
        ts = _parse_ts(body.get("ts"))
        result = self.store.delist_company(group, code, ts, app.id)
        return {"company": self._company_view(result["company"]),
                "liquidated": result["liquidated"]}

    def _company_settle(self, app: AppAccount, code: str,
                        body: dict) -> dict:
        group = self._stock_group(body)
        period = _parse_period(body.get("period") or body.get("date"))
        date = period[:10]
        profit_cents = _int_field(body, "profit_cents")
        if profit_cents is None:
            raise BadRequest("profit_cents is required")
        key = _idem_key(body, required=True)
        ts = _parse_ts(body.get("ts"))
        given_price = _int_field(body, "price_cents", minimum=1)

        with self.store.transaction():
            found = self.store.get_stock_idempotent(key)
            req_hash = _request_hash(body, ignore=("ts",))
            if found is not None:
                if found["request_hash"] != req_hash:
                    raise Conflict(
                        "idempotency_key reused with a different payload")
                return json.loads(found["response_json"])

            company = self._company_get(group, code)

            existing = self.store.get_company_period_result(
                group, code, period)
            if existing is not None:
                response = {
                    "company": self._company_view(company),
                    "result": existing,
                }
                self.store.put_stock_idempotent(key, app.id, req_hash,
                                                response, ts)
                return response
            if company["status"] != "active":
                raise StockError("COMPANY_DELISTED", "公司已退市")

            total_shares = int(company["total_shares"])
            dividend_total = (profit_cents * 20 // 100
                              if profit_cents > 0 else 0)
            salary = profit_cents * 10 // 100 if profit_cents > 0 else 0
            cash_after = int(company["cash_cents"]) + profit_cents \
                - dividend_total - salary
            allocated = 0
            if dividend_total > 0:
                holders: dict[str, int] = {}
                for holder in self.store.list_company_shareholders(
                        group, code):
                    name = holder["name"]
                    holders[name] = holders.get(name, 0) + int(holder["shares"])
                for holder in self.store.list_company_position_holders(
                        group, code):
                    name = holder["name"]
                    holders[name] = holders.get(name, 0) + int(holder["qty"])
                for name, shares in holders.items():
                    amount = dividend_total * shares // total_shares
                    if amount <= 0:
                        continue
                    self.store.credit_coin_cents(
                        group, name, amount, "company_dividend",
                        code, ts, app.id,
                        idempotency_key=f"company:dividend:{group}:{code}:"
                                        f"{period}:{name}")
                    allocated += amount
            if dividend_total > allocated:
                cash_after += dividend_total - allocated
            if salary > 0:
                self.store.credit_coin_cents(
                    group, company["owner"], salary, "company_salary",
                    code, ts, app.id,
                    idempotency_key=f"company:salary:{group}:{code}:{period}")

            covered = 0
            if cash_after < 0:
                deficit = -cash_after
                covered_today = self.store.sum_company_cover_today(
                    group, code, date)
                owner = self.store.get_player(group, company["owner"])
                owner_cents = int(owner.coin_cents) if owner else 0
                start_cents = owner_cents + covered_today
                remaining_cap = max(
                    0, start_cents // 10 - covered_today)
                covered = min(deficit, remaining_cap)
                if covered > 0:
                    self.store.credit_coin_cents(
                        group, company["owner"], -covered,
                        "company_loss_cover", code, ts, app.id,
                        idempotency_key=f"company:loss:{group}:{code}:"
                                        f"{period}")
                    cash_after += covered
                if covered:
                    self.store.insert_company_event(
                        group, code, date, "owner_cover", -covered, ts)

            prev = max(1, int(company["price_cents"]))
            day_open = int(company["day_open_price_cents"] or 0)
            if company["day_open_date"] != date or day_open <= 0:
                day_open = prev
            if given_price is not None:
                raw_price = given_price
            else:
                raw_price = _company_theoretical_price(
                    cash_after, total_shares,
                    self.store.recent_company_daily_totals(group, code, 3),
                    f"{group}|{code}|{period}")
            price_after = _limit_company_price(
                raw_price, prev, day_open, hourly=len(period) > 10)
            self.store.apply_company_period_settlement(
                group, code, period, date, profit_cents, cash_after,
                dividend_total, salary, covered, price_after, day_open, ts)
            if cash_after < 0:
                self.store.insert_company_event(
                    group, code, date, "bankruptcy", cash_after, ts)
                self.store.delist_company(group, code, ts, app.id)

            company = self._company_get(group, code)
            result = self.store.get_company_period_result(
                group, code, period)
            response = {"company": self._company_view(company),
                        "result": result, "covered_cents": covered}
            self.store.put_stock_idempotent(key, app.id, req_hash,
                                            response, ts)
        return response

    def _admin_players(self, body: dict) -> dict:
        action = _str_field(body, "action", max_len=40)
        group = normalize_title(body.get("group"))
        if not group:
            raise BadRequest("group is required")
        ts = _parse_ts(body.get("ts"))
        if action == "delete_phantoms":
            purge = bool(body.get("purge_history", False))
            return {"deleted": self.store.delete_phantom_players(group, purge)}
        if action == "clear_group":
            purge = bool(body.get("purge_history", False))
            return self.store.clear_group_data(group, purge)
        name = normalize_name(body.get("name"))
        if not name:
            raise BadRequest("name is required")
        if action == "get":
            return {"player": self.store.admin_get_player(group, name)}
        if action == "add_coins":
            amount = _int_field(body, "amount")
            if amount is None or amount == 0:
                raise BadRequest("amount must be a non-zero integer")
            return {"coins": self.store.admin_add_coins(group, name, amount, ts)}
        if action == "set_coins":
            value = _int_field(body, "coins", minimum=0)
            if value is None:
                raise BadRequest("coins is required")
            return {"coins": self.store.admin_set_coins(group, name, value, ts)}
        if action == "set_charm":
            value = _num_field(body, "charm")
            if value is None or value < 0:
                raise BadRequest("charm must be >= 0")
            self.store.admin_set_charm(group, name, value, ts)
            return {"charm": value}
        if action == "clear_master":
            self.store.admin_clear_master(group, name)
            return {"status": "ok"}
        if action == "delete":
            purge = bool(body.get("purge_history", False))
            return self.store.delete_player(group, name, purge)
        raise BadRequest(f"unknown action: {action}")

    # ---------- internal RPC ----------

    def _internal_call(self, app: AppAccount, body: dict) -> dict:
        method = body.get("method")
        if not isinstance(method, str) or method not in _RPC_METHODS:
            raise Forbidden(f"method not allowed: {method}")
        if method in _ADMIN_RPC_METHODS and "admin" not in app.scopes:
            raise Forbidden(f"app {app.id} lacks admin scope for {method}")
        args = body.get("args") or []
        kwargs = body.get("kwargs") or {}
        if not isinstance(args, list) or not isinstance(kwargs, dict):
            raise BadRequest("args must be a list and kwargs an object")
        tx_id = body.get("tx_id")
        if tx_id:
            self._reap_expired()
            with self._tx_lock:
                session = self._txs.get(tx_id)
            if session is None:
                raise Conflict("transaction not found or expired")
            with session.lock:
                session.touch()
                result = getattr(session.store, method)(*args, **kwargs)
        else:
            result = getattr(self.store, method)(*args, **kwargs)
        return {"result": _jsonable(result)}
