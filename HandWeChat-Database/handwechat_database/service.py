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
                     ServiceError, Unauthorized)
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


def _request_hash(body: dict) -> str:
    raw = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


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
