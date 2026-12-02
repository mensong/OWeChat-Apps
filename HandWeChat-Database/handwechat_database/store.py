"""SQLite 持久化：建表、事务、玩家、账务与游戏状态访问。

本模块由 WeChatBot 的 game/store.py 迁移而来，增加：
- 多应用来源（app_id）与幂等键；
- 魅力流水表；
- 服务端配置（settings）与魅力衰减结算；
- 可嵌套事务，供远程事务会话复用。
"""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from .config import DEFAULT_SETTINGS
from .errors import Conflict
from .models import DivorceRequest, Player, Proposal, RedPacket
from .util import fmt_iso, parse_iso, round2

_PLAYER_COLS = ("group_key, name, coins, charm, charm_anchor, master, enslaved_at, "
                "is_phantom, created_at, last_seen_at, last_signin_date, signin_streak, "
                "last_work_at, last_rebel_at, last_interact_at, last_ransom_at, "
                "total_charm_gained, total_gift_spent, total_gift_charm, "
                "spouse, married_at, last_job_at, last_rob_at, marriage_paid")

_SCHEMA_TABLES = """
CREATE TABLE IF NOT EXISTS players (
  group_key        TEXT    NOT NULL,
  name             TEXT    NOT NULL,
  coins            INTEGER NOT NULL DEFAULT 200 CHECK (coins >= 0),
  charm            REAL    NOT NULL DEFAULT 10,
  charm_anchor     TEXT    NOT NULL,
  master           TEXT,
  enslaved_at      TEXT,
  is_phantom       INTEGER NOT NULL DEFAULT 0,
  created_at       TEXT    NOT NULL,
  last_seen_at     TEXT    NOT NULL,
  last_signin_date TEXT,
  signin_streak    INTEGER NOT NULL DEFAULT 0,
  last_work_at     TEXT,
  last_rebel_at    TEXT,
  last_interact_at TEXT,
  last_ransom_at   TEXT,
  spouse           TEXT,
  married_at       TEXT,
  total_charm_gained REAL  NOT NULL DEFAULT 0,
  total_gift_spent   INTEGER NOT NULL DEFAULT 0,
  total_gift_charm   REAL  NOT NULL DEFAULT 0,
  last_job_at        TEXT,
  last_rob_at        TEXT,
  marriage_paid      INTEGER NOT NULL DEFAULT 0,
  updated_at         TEXT,
  PRIMARY KEY (group_key, name)
);

CREATE TABLE IF NOT EXISTS gift_events (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  group_key  TEXT    NOT NULL,
  ts         TEXT    NOT NULL,
  sender     TEXT    NOT NULL,
  receiver   TEXT    NOT NULL,
  gift_id    TEXT    NOT NULL,
  gift_name  TEXT    NOT NULL,
  count      INTEGER NOT NULL,
  cost       INTEGER NOT NULL,
  charm_gain REAL    NOT NULL,
  app_id     TEXT    NOT NULL DEFAULT 'social-game'
);

CREATE TABLE IF NOT EXISTS coin_ledger (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  group_key      TEXT    NOT NULL,
  ts             TEXT    NOT NULL,
  actor          TEXT    NOT NULL,
  counterparty   TEXT,
  amount         INTEGER NOT NULL,
  reason         TEXT    NOT NULL,
  balance_after  INTEGER NOT NULL,
  app_id         TEXT    NOT NULL DEFAULT 'social-game',
  idempotency_key TEXT
);

CREATE TABLE IF NOT EXISTS charm_ledger (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  group_key      TEXT    NOT NULL,
  ts             TEXT    NOT NULL,
  actor          TEXT    NOT NULL,
  counterparty   TEXT,
  amount         REAL    NOT NULL,
  reason         TEXT    NOT NULL,
  balance_after  REAL    NOT NULL,
  app_id         TEXT    NOT NULL DEFAULT 'social-game',
  idempotency_key TEXT
);

CREATE TABLE IF NOT EXISTS idempotency (
  app_id       TEXT NOT NULL,
  key          TEXT NOT NULL,
  action       TEXT NOT NULL,
  request_hash TEXT NOT NULL,
  response_json TEXT NOT NULL,
  created_at   TEXT NOT NULL,
  PRIMARY KEY (app_id, key)
);

CREATE TABLE IF NOT EXISTS settings (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS daily_counters (
  group_key TEXT    NOT NULL,
  date      TEXT    NOT NULL,
  name      TEXT    NOT NULL,
  action    TEXT    NOT NULL,
  count     INTEGER NOT NULL DEFAULT 0,
  amount    INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (group_key, date, name, action)
);

CREATE TABLE IF NOT EXISTS proposals (
  group_key   TEXT    NOT NULL,
  target      TEXT    NOT NULL,
  proposer    TEXT    NOT NULL,
  bride_price INTEGER NOT NULL,
  status      TEXT    NOT NULL DEFAULT 'pending',
  created_at  TEXT    NOT NULL,
  rejected_at TEXT,
  PRIMARY KEY (group_key, target)
);

CREATE TABLE IF NOT EXISTS divorce_requests (
  group_key  TEXT NOT NULL,
  target     TEXT NOT NULL,
  requester  TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (group_key, target)
);

CREATE TABLE IF NOT EXISTS red_packets (
  id               INTEGER PRIMARY KEY AUTOINCREMENT,
  group_key        TEXT    NOT NULL,
  date             TEXT    NOT NULL,
  total            INTEGER NOT NULL,
  pieces           INTEGER NOT NULL,
  remaining_amount INTEGER NOT NULL,
  remaining_pieces INTEGER NOT NULL,
  scheduled_at     TEXT    NOT NULL,
  created_at       TEXT    NOT NULL,
  opened_at        TEXT,
  status           TEXT    NOT NULL DEFAULT 'scheduled',
  UNIQUE (group_key, date)
);

CREATE TABLE IF NOT EXISTS red_packet_grabs (
  packet_id INTEGER NOT NULL,
  name      TEXT    NOT NULL,
  amount    INTEGER NOT NULL,
  ts        TEXT    NOT NULL,
  PRIMARY KEY (packet_id, name)
);
"""

_SCHEMA_INDEXES = """
CREATE INDEX IF NOT EXISTS idx_players_master ON players(group_key, master);
CREATE INDEX IF NOT EXISTS idx_gift_events_group_ts ON gift_events(group_key, ts);
CREATE INDEX IF NOT EXISTS idx_coin_ledger_group_ts ON coin_ledger(group_key, ts);
CREATE INDEX IF NOT EXISTS idx_coin_ledger_actor_ts ON coin_ledger(group_key, actor, ts);
CREATE INDEX IF NOT EXISTS idx_coin_ledger_idem
  ON coin_ledger(app_id, idempotency_key) WHERE idempotency_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_charm_ledger_group_ts ON charm_ledger(group_key, ts);
CREATE INDEX IF NOT EXISTS idx_charm_ledger_actor_ts ON charm_ledger(group_key, actor, ts);
CREATE INDEX IF NOT EXISTS idx_charm_ledger_idem
  ON charm_ledger(app_id, idempotency_key) WHERE idempotency_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_proposals_proposer ON proposals(group_key, proposer);
"""


def _validate_settings(settings: dict) -> None:
    initial = settings.get("initial_coins")
    if isinstance(initial, bool) or not isinstance(initial, int) or initial < 0:
        raise ValueError("initial_coins must be int >= 0")
    base = settings.get("charm_base")
    if isinstance(base, bool) or not isinstance(base, (int, float)) or base < 0:
        raise ValueError("charm_base must be number >= 0")
    period = settings.get("charm_decay_period_days")
    if isinstance(period, bool) or not isinstance(period, int) or period <= 0:
        raise ValueError("charm_decay_period_days must be int > 0")
    rate = settings.get("charm_decay_rate")
    if isinstance(rate, bool) or not isinstance(rate, (int, float)) \
            or not 0 <= rate < 1:
        raise ValueError("charm_decay_rate must be in [0, 1)")


class Store:
    def __init__(self, db_path: str | Path, busy_timeout_ms: int = 5000,
                 settings: Optional[dict] = None, init: bool = True):
        raw_path = str(db_path)
        if raw_path == ":memory:":
            # 事务会话会新建连接，内存库必须共享缓存才能看到同一份数据。
            raw_path = "file::memory:?cache=shared"
        self.db_path = raw_path
        self._uri = raw_path.startswith("file:")
        self.busy_timeout_ms = int(busy_timeout_ms)
        if init and not self._uri:
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._tx_depth = 0
        self._conn = sqlite3.connect(self.db_path, isolation_level=None,
                                     check_same_thread=False, uri=self._uri)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            if init:
                self._conn.executescript(_SCHEMA_TABLES)
                self._migrate_columns()
                self._conn.executescript(_SCHEMA_INDEXES)
                self._init_settings(settings or {})
            self._settings = self._read_settings()

    def _migrate_columns(self) -> None:
        def add(table: str, column: str, ddl: str) -> None:
            cols = {r["name"] for r in
                    self._conn.execute(f"PRAGMA table_info({table})")}
            if column not in cols:
                self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {ddl}")

        add("players", "updated_at", "updated_at TEXT")
        add("players", "last_interact_at", "last_interact_at TEXT")
        add("players", "last_ransom_at", "last_ransom_at TEXT")
        add("players", "spouse", "spouse TEXT")
        add("players", "married_at", "married_at TEXT")
        add("players", "last_job_at", "last_job_at TEXT")
        add("players", "last_rob_at", "last_rob_at TEXT")
        add("players", "marriage_paid",
            "marriage_paid INTEGER NOT NULL DEFAULT 0")
        add("players", "total_charm_gained",
            "total_charm_gained REAL NOT NULL DEFAULT 0")
        add("players", "total_gift_spent",
            "total_gift_spent INTEGER NOT NULL DEFAULT 0")
        add("players", "total_gift_charm",
            "total_gift_charm REAL NOT NULL DEFAULT 0")
        add("coin_ledger", "app_id",
            "app_id TEXT NOT NULL DEFAULT 'social-game'")
        add("coin_ledger", "idempotency_key", "idempotency_key TEXT")
        add("gift_events", "app_id",
            "app_id TEXT NOT NULL DEFAULT 'social-game'")

    def _init_settings(self, settings: dict) -> None:
        _validate_settings({**DEFAULT_SETTINGS, **settings})
        count = self._conn.execute("SELECT COUNT(*) AS c FROM settings").fetchone()["c"]
        if count:
            return
        for key, value in {**DEFAULT_SETTINGS, **settings}.items():
            self._conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?)",
                (key, json.dumps(value)),
            )

    def _read_settings(self) -> dict:
        merged = dict(DEFAULT_SETTINGS)
        for row in self._conn.execute("SELECT key, value FROM settings"):
            if row["key"] in merged:
                merged[row["key"]] = json.loads(row["value"])
        return merged

    def settings(self) -> dict:
        with self._lock:
            return dict(self._settings)

    def update_settings(self, changes: dict) -> dict:
        if not isinstance(changes, dict) or not changes:
            raise ValueError("settings changes must be a non-empty object")
        unknown = set(changes) - set(DEFAULT_SETTINGS)
        if unknown:
            raise ValueError(f"unknown settings keys: {sorted(unknown)}")
        merged = {**self._settings, **changes}
        _validate_settings(merged)
        with self._lock:
            for key, value in changes.items():
                self._conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key, json.dumps(value)),
                )
            self._settings = merged
        return dict(self._settings)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ---------- transactions ----------

    @contextmanager
    def transaction(self):
        """可嵌套事务；外层负责 BEGIN / COMMIT / ROLLBACK。"""
        with self._lock:
            if self._tx_depth == 0:
                self._conn.execute("BEGIN IMMEDIATE")
            self._tx_depth += 1
            try:
                yield self._conn
            except BaseException:
                self._tx_depth -= 1
                if self._tx_depth == 0:
                    self._conn.rollback()
                raise
            else:
                self._tx_depth -= 1
                if self._tx_depth == 0:
                    self._conn.commit()

    def begin_session(self) -> None:
        with self._lock:
            if self._tx_depth != 0:
                raise RuntimeError("transaction already active")
            self._conn.execute("BEGIN IMMEDIATE")
            self._tx_depth = 1

    def commit_session(self) -> None:
        with self._lock:
            if self._tx_depth == 0:
                return
            self._tx_depth = 0
            self._conn.commit()

    def rollback_session(self) -> None:
        with self._lock:
            if self._tx_depth == 0:
                return
            self._tx_depth = 0
            self._conn.rollback()

    # ---------- players ----------

    @staticmethod
    def _player(row) -> Optional[Player]:
        if row is None:
            return None
        return Player(**{k: row[k] for k in row.keys()})

    def _insert_player(self, group: str, name: str, now_iso: str,
                       phantom: int) -> None:
        s = self._settings
        self._conn.execute(
            """INSERT OR IGNORE INTO players
               (group_key, name, coins, charm, charm_anchor, is_phantom,
                created_at, last_seen_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (group, name, s["initial_coins"], float(s["charm_base"]), now_iso,
             phantom, now_iso, now_iso, now_iso),
        )

    def ensure_player(self, group: str, name: str, now_iso: str,
                      phantom: int = 0) -> Player:
        """不存在则按服务端初始值创建；已存在则原样返回。"""
        with self._lock:
            self._conn.execute(
                """INSERT OR IGNORE INTO players
                   (group_key, name, coins, charm, charm_anchor, is_phantom,
                    created_at, last_seen_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (group, name, self._settings["initial_coins"],
                 float(self._settings["charm_base"]), now_iso, phantom,
                 now_iso, now_iso, now_iso),
            )
        return self.get_player(group, name)

    def upsert_player(self, group: str, name: str, now_iso: str) -> Player:
        with self._lock:
            self._conn.execute(
                """INSERT INTO players
                   (group_key, name, coins, charm, charm_anchor, is_phantom,
                    created_at, last_seen_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?)
                   ON CONFLICT(group_key, name) DO UPDATE SET
                     last_seen_at = excluded.last_seen_at,
                     is_phantom = 0,
                     updated_at = excluded.updated_at""",
                (group, name, self._settings["initial_coins"],
                 float(self._settings["charm_base"]), now_iso, now_iso, now_iso,
                 now_iso),
            )
            return self.get_player(group, name)

    def get_player(self, group: str, name: str) -> Optional[Player]:
        with self._lock:
            row = self._conn.execute(
                f"SELECT {_PLAYER_COLS} FROM players WHERE group_key=? AND name=?",
                (group, name),
            ).fetchone()
        return self._player(row)

    def find_player_ci(self, group: str, name: str) -> Optional[Player]:
        with self._lock:
            row = self._conn.execute(
                f"SELECT {_PLAYER_COLS} FROM players WHERE group_key=? AND LOWER(name)=LOWER(?)",
                (group, name),
            ).fetchone()
        return self._player(row)

    def resolve_player(self, group: str, name: str) -> Optional[Player]:
        """精确 → 忽略大小写 → 已知玩家最长前缀。"""
        p = self.get_player(group, name)
        if p is not None:
            return p
        p = self.find_player_ci(group, name)
        if p is not None:
            return p
        with self._lock:
            rows = self._conn.execute(
                "SELECT name FROM players WHERE group_key=?", (group,)
            ).fetchall()
        low = name.lower()
        candidates = [r["name"] for r in rows if low.startswith(r["name"].lower())]
        if candidates:
            return self.get_player(group, max(candidates, key=len))
        return None

    def match_player_prefix(self, group: str, text: str) -> Optional[str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT name FROM players WHERE group_key=?", (group,)
            ).fetchall()
        low = text.lower()
        candidates = [r["name"] for r in rows
                      if r["name"] and low.startswith(r["name"].lower())]
        if not candidates:
            return None
        return max(candidates, key=len)

    def get_or_create_target(self, group: str, name: str, now_iso: str,
                             auto_create: bool) -> Optional[Player]:
        p = self.resolve_player(group, name)
        if p is not None:
            return p
        if not auto_create or not 1 <= len(name) <= 20:
            return None
        with self._lock:
            self._insert_player(group, name, now_iso, phantom=1)
        return self.get_player(group, name)

    def update_charm(self, group: str, name: str, charm: float,
                     anchor_iso: str, reason: str = "update",
                     counterparty: Optional[str] = None,
                     app_id: str = "social-game") -> None:
        charm = round2(charm)
        with self.transaction():
            row = self._conn.execute(
                "SELECT charm FROM players WHERE group_key=? AND name=?",
                (group, name),
            ).fetchone()
            if row is None:
                raise LookupError(f"player not found: {name}")
            delta = round2(charm - row["charm"])
            self._conn.execute(
                "UPDATE players SET charm=?, charm_anchor=?, updated_at=? "
                "WHERE group_key=? AND name=?",
                (charm, anchor_iso, anchor_iso, group, name),
            )
            if delta:
                self._insert_charm_ledger(
                    group, anchor_iso, name, counterparty, delta, reason,
                    charm, app_id, None)

    def effective_charm(self, group: str, name: str,
                        now_iso: str) -> tuple[float, str]:
        """惰性魅力衰减结算，返回 (当前魅力, 衰减锚点)。"""
        with self.transaction():
            row = self._conn.execute(
                "SELECT charm, charm_anchor FROM players "
                "WHERE group_key=? AND name=?",
                (group, name),
            ).fetchone()
            if row is None:
                raise LookupError(f"player not found: {name}")
            charm = row["charm"]
            anchor_iso = row["charm_anchor"]
            s = self._settings
            base = float(s["charm_base"])
            period_days = int(s["charm_decay_period_days"])
            rate = float(s["charm_decay_rate"])
            now = parse_iso(now_iso)
            anchor = parse_iso(anchor_iso)
            periods = int((now - anchor).total_seconds() // (period_days * 86400))
            if periods > 0 and charm > base:
                new_charm = round2(base + (charm - base) * ((1 - rate) ** periods))
                new_anchor = anchor + timedelta(days=period_days * periods)
                new_anchor_iso = fmt_iso(new_anchor)
                delta = round2(new_charm - charm)
                self._conn.execute(
                    "UPDATE players SET charm=?, charm_anchor=?, updated_at=? "
                    "WHERE group_key=? AND name=?",
                    (new_charm, new_anchor_iso, now_iso, group, name),
                )
                self._insert_charm_ledger(
                    group, now_iso, name, None, delta, "decay",
                    new_charm, "system", None)
                return new_charm, new_anchor_iso
            return charm, anchor_iso

    def adjust_charm(self, group: str, name: str, delta: float, reason: str,
                     counterparty: Optional[str], ts_iso: str,
                     app_id: str = "social-game",
                     idempotency_key: Optional[str] = None) -> float:
        delta = round2(float(delta))
        with self.transaction():
            if idempotency_key:
                found = self._find_charm_idempotent(app_id, idempotency_key)
                if found is not None:
                    if round2(found["amount"]) != delta:
                        raise Conflict(
                            "idempotency key reused with different charm amount")
                    return found["balance_after"]
            charm, _anchor = self.effective_charm(group, name, ts_iso)
            new_charm = round2(max(0.0, charm + delta))
            actual = round2(new_charm - charm)
            if actual:
                self._conn.execute(
                    """UPDATE players
                       SET charm=?, updated_at=?,
                           total_charm_gained = total_charm_gained
                             + CASE WHEN ? > 0 THEN ? ELSE 0 END
                       WHERE group_key=? AND name=?""",
                    (new_charm, ts_iso, actual, actual, group, name),
                )
                self._insert_charm_ledger(
                    group, ts_iso, name, counterparty, actual, reason,
                    new_charm, app_id, idempotency_key)
            return new_charm

    def set_master(self, group: str, name: str, master: Optional[str],
                   ts_iso: str) -> None:
        with self._lock:
            if master is None:
                self._conn.execute(
                    "UPDATE players SET master=NULL, enslaved_at=NULL, updated_at=? "
                    "WHERE group_key=? AND name=?",
                    (ts_iso, group, name),
                )
            else:
                self._conn.execute(
                    "UPDATE players SET master=?, enslaved_at=?, updated_at=? "
                    "WHERE group_key=? AND name=?",
                    (master, ts_iso, ts_iso, group, name),
                )

    def list_players(self, group: str) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                """SELECT name, coins, charm, master, is_phantom, signin_streak,
                          last_signin_date, last_work_at, last_rebel_at, spouse
                   FROM players WHERE group_key=?
                   ORDER BY is_phantom ASC, coins DESC, name ASC""",
                (group,),
            ).fetchall()
        return [dict(r) for r in rows]

    def married_pairs(self, group: str, limit: int) -> list[tuple[str, str, int]]:
        with self._lock:
            rows = self._conn.execute(
                """SELECT p.name AS a, p.spouse AS b,
                          CASE WHEN p.marriage_paid > 0 THEN p.marriage_paid
                               ELSE s.marriage_paid END AS price
                   FROM players p
                   JOIN players s ON s.group_key = p.group_key AND s.name = p.spouse
                   WHERE p.group_key=? AND p.spouse IS NOT NULL AND p.name < p.spouse
                   ORDER BY price DESC, p.married_at DESC, p.name ASC
                   LIMIT ?""",
                (group, limit),
            ).fetchall()
        return [(r["a"], r["b"], r["price"] or 0) for r in rows]

    def list_groups(self) -> list[str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT DISTINCT group_key FROM players ORDER BY group_key"
            ).fetchall()
        return [r["group_key"] for r in rows]

    def admin_add_coins(self, group: str, name: str, amount: int,
                        ts_iso: str) -> int:
        return self.adjust_coins(group, name, amount, "admin", None, ts_iso,
                                 app_id="admin")

    def admin_set_coins(self, group: str, name: str, value: int,
                        ts_iso: str) -> int:
        value = int(value)
        if value < 0:
            raise ValueError("coins must be >= 0")
        with self.transaction():
            row = self._conn.execute(
                "SELECT coins FROM players WHERE group_key=? AND name=?",
                (group, name),
            ).fetchone()
            if row is None:
                raise LookupError(f"player not found: {name}")
            delta = value - row["coins"]
            self._conn.execute(
                "UPDATE players SET coins=?, updated_at=? WHERE group_key=? AND name=?",
                (value, ts_iso, group, name),
            )
            if delta:
                self._insert_coin_ledger(
                    group, ts_iso, name, None, delta, "admin_set", value,
                    "admin", None)
        return value

    def admin_set_charm(self, group: str, name: str, value: float,
                        ts_iso: Optional[str] = None) -> None:
        value = round2(float(value))
        if value < 0:
            raise ValueError("charm must be >= 0")
        ts = ts_iso or fmt_iso(datetime.now().astimezone())
        with self.transaction():
            row = self._conn.execute(
                "SELECT charm FROM players WHERE group_key=? AND name=?",
                (group, name),
            ).fetchone()
            if row is None:
                raise LookupError(f"player not found: {name}")
            delta = round2(value - row["charm"])
            self._conn.execute(
                "UPDATE players SET charm=?, updated_at=? WHERE group_key=? AND name=?",
                (value, ts, group, name),
            )
            if delta:
                self._insert_charm_ledger(
                    group, ts, name, None, delta, "admin_set", value,
                    "admin", None)

    def admin_clear_master(self, group: str, name: str) -> None:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE players SET master=NULL, enslaved_at=NULL WHERE group_key=? AND name=?",
                (group, name),
            )
            if cur.rowcount == 0:
                raise LookupError(f"player not found: {name}")

    def admin_get_player(self, group: str, name: str) -> dict:
        with self._lock:
            row = self._conn.execute(
                "SELECT name, coins, charm, master FROM players WHERE group_key=? AND name=?",
                (group, name),
            ).fetchone()
        if row is None:
            raise LookupError(f"player not found: {name}")
        return dict(row)

    def delete_player(self, group: str, name: str,
                      purge_history: bool = False) -> dict:
        with self.transaction():
            exists = self._conn.execute(
                "SELECT 1 FROM players WHERE group_key=? AND name=?",
                (group, name),
            ).fetchone()
            if exists is None:
                raise LookupError(f"player not found: {name}")
            freed = self._conn.execute(
                "UPDATE players SET master=NULL, enslaved_at=NULL "
                "WHERE group_key=? AND master=?",
                (group, name),
            ).rowcount
            self._conn.execute(
                "DELETE FROM daily_counters WHERE group_key=? AND name=?",
                (group, name),
            )
            self._conn.execute(
                "DELETE FROM proposals WHERE group_key=? AND (target=? OR proposer=?)",
                (group, name, name),
            )
            if purge_history:
                self._conn.execute(
                    "DELETE FROM coin_ledger WHERE group_key=? AND (actor=? OR counterparty=?)",
                    (group, name, name),
                )
                self._conn.execute(
                    "DELETE FROM charm_ledger WHERE group_key=? AND (actor=? OR counterparty=?)",
                    (group, name, name),
                )
                self._conn.execute(
                    "DELETE FROM gift_events WHERE group_key=? AND (sender=? OR receiver=?)",
                    (group, name, name),
                )
            self._conn.execute(
                "DELETE FROM players WHERE group_key=? AND name=?",
                (group, name),
            )
        return {"released_slaves": freed}

    def delete_phantom_players(self, group: str,
                               purge_history: bool = False) -> int:
        with self.transaction():
            names = [r["name"] for r in self._conn.execute(
                "SELECT name FROM players WHERE group_key=? AND is_phantom=1",
                (group,),
            ).fetchall()]
            if not names:
                return 0
            placeholders = ",".join("?" for _ in names)
            self._conn.execute(
                f"""UPDATE players SET master=NULL, enslaved_at=NULL
                    WHERE group_key=? AND master IN ({placeholders})""",
                (group, *names),
            )
            self._conn.execute(
                f"DELETE FROM daily_counters WHERE group_key=? AND name IN ({placeholders})",
                (group, *names),
            )
            if purge_history:
                for name in names:
                    self._conn.execute(
                        "DELETE FROM coin_ledger WHERE group_key=? AND (actor=? OR counterparty=?)",
                        (group, name, name),
                    )
                    self._conn.execute(
                        "DELETE FROM charm_ledger WHERE group_key=? AND (actor=? OR counterparty=?)",
                        (group, name, name),
                    )
                    self._conn.execute(
                        "DELETE FROM gift_events WHERE group_key=? AND (sender=? OR receiver=?)",
                        (group, name, name),
                    )
            cur = self._conn.execute(
                "DELETE FROM players WHERE group_key=? AND is_phantom=1",
                (group,),
            )
        return cur.rowcount

    def clear_group_data(self, group: str, purge_history: bool = False) -> dict:
        with self.transaction():
            n = self._conn.execute(
                "SELECT COUNT(*) AS c FROM players WHERE group_key=?",
                (group,),
            ).fetchone()["c"]
            self._conn.execute(
                "DELETE FROM daily_counters WHERE group_key=?", (group,),
            )
            self._conn.execute(
                "DELETE FROM proposals WHERE group_key=?", (group,),
            )
            if purge_history:
                self._conn.execute(
                    "DELETE FROM coin_ledger WHERE group_key=?", (group,),
                )
                self._conn.execute(
                    "DELETE FROM charm_ledger WHERE group_key=?", (group,),
                )
                self._conn.execute(
                    "DELETE FROM gift_events WHERE group_key=?", (group,),
                )
            self._conn.execute(
                "DELETE FROM players WHERE group_key=?", (group,),
            )
        return {"players": n, "purged_history": purge_history}

    def slaves(self, group: str, master: str) -> list[Player]:
        with self._lock:
            rows = self._conn.execute(
                f"""SELECT {_PLAYER_COLS} FROM players
                    WHERE group_key=? AND master=? ORDER BY enslaved_at ASC, name ASC""",
                (group, master),
            ).fetchall()
        return [self._player(r) for r in rows]

    def slave_count(self, group: str, master: str) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS c FROM players WHERE group_key=? AND master=?",
                (group, master),
            ).fetchone()
        return row["c"]

    # ---------- ledgers ----------

    def _insert_coin_ledger(self, group, ts, actor, counterparty, amount,
                            reason, balance_after, app_id, key) -> None:
        self._conn.execute(
            """INSERT INTO coin_ledger
               (group_key, ts, actor, counterparty, amount, reason,
                balance_after, app_id, idempotency_key)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (group, ts, actor, counterparty, amount, reason, balance_after,
             app_id, key),
        )

    def _insert_charm_ledger(self, group, ts, actor, counterparty, amount,
                             reason, balance_after, app_id, key) -> None:
        self._conn.execute(
            """INSERT INTO charm_ledger
               (group_key, ts, actor, counterparty, amount, reason,
                balance_after, app_id, idempotency_key)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (group, ts, actor, counterparty, amount, reason, balance_after,
             app_id, key),
        )

    def _find_coin_idempotent(self, app_id: str, key: str):
        return self._conn.execute(
            "SELECT amount, balance_after FROM coin_ledger "
            "WHERE app_id=? AND idempotency_key=?",
            (app_id, key),
        ).fetchone()

    def _find_charm_idempotent(self, app_id: str, key: str):
        return self._conn.execute(
            "SELECT amount, balance_after FROM charm_ledger "
            "WHERE app_id=? AND idempotency_key=?",
            (app_id, key),
        ).fetchone()

    def get_idempotent(self, app_id: str, key: str) -> Optional[dict]:
        with self._lock:
            row = self._conn.execute(
                "SELECT action, request_hash, response_json, created_at "
                "FROM idempotency WHERE app_id=? AND key=?",
                (app_id, key),
            ).fetchone()
        return None if row is None else dict(row)

    def put_idempotent(self, app_id: str, key: str, action: str,
                       request_hash: str, response: dict, ts_iso: str) -> None:
        with self._lock:
            self._conn.execute(
                """INSERT INTO idempotency
                   (app_id, key, action, request_hash, response_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(app_id, key) DO NOTHING""",
                (app_id, key, action, request_hash,
                 json.dumps(response, ensure_ascii=False, sort_keys=True), ts_iso),
            )

    def adjust_coins(self, group: str, name: str, delta: int, reason: str,
                     counterparty: Optional[str], ts_iso: str,
                     app_id: str = "social-game",
                     idempotency_key: Optional[str] = None) -> int:
        delta = int(delta)
        with self.transaction():
            if idempotency_key:
                found = self._find_coin_idempotent(app_id, idempotency_key)
                if found is not None:
                    if found["amount"] != delta:
                        raise Conflict(
                            "idempotency key reused with different coin amount")
                    return found["balance_after"]
            row = self._conn.execute(
                "SELECT coins FROM players WHERE group_key=? AND name=?",
                (group, name),
            ).fetchone()
            if row is None:
                raise LookupError(f"player not found: {name}")
            new_balance = row["coins"] + delta
            if new_balance < 0:
                raise ValueError(f"insufficient coins for {name}")
            self._conn.execute(
                "UPDATE players SET coins=?, updated_at=? WHERE group_key=? AND name=?",
                (new_balance, ts_iso, group, name),
            )
            self._insert_coin_ledger(
                group, ts_iso, name, counterparty, delta, reason, new_balance,
                app_id, idempotency_key)
        return new_balance

    def coin_rank(self, group: str, limit: int,
                  active_only: bool = True) -> list[tuple[str, int]]:
        where = "group_key=?"
        if active_only:
            where += " AND is_phantom=0 AND last_signin_date IS NOT NULL"
        with self._lock:
            rows = self._conn.execute(
                f"""SELECT name, coins FROM players WHERE {where}
                    ORDER BY coins DESC, name ASC LIMIT ?""",
                (group, limit),
            ).fetchall()
        return [(r["name"], r["coins"]) for r in rows]

    def coin_rank_position(self, group: str, coins: int) -> int:
        with self._lock:
            row = self._conn.execute(
                """SELECT COUNT(*) AS c FROM players
                   WHERE group_key=? AND is_phantom=0 AND last_signin_date IS NOT NULL
                     AND coins > ?""",
                (group, coins),
            ).fetchone()
        return row["c"] + 1

    def charm_rank(self, group: str, limit: int, now_iso: Optional[str] = None,
                   active_only: bool = True) -> list[tuple[str, float]]:
        where = "group_key=?"
        if active_only:
            where += " AND is_phantom=0 AND last_signin_date IS NOT NULL"
        if now_iso:
            with self.transaction():
                rows = self._conn.execute(
                    f"SELECT name FROM players WHERE {where}", (group,)
                ).fetchall()
                for r in rows:
                    self.effective_charm(group, r["name"], now_iso)
        with self._lock:
            rows = self._conn.execute(
                f"""SELECT name, charm FROM players WHERE {where}
                    ORDER BY charm DESC, name ASC LIMIT ?""",
                (group, limit),
            ).fetchall()
        return [(r["name"], r["charm"]) for r in rows]

    def charm_rank_position(self, group: str, charm: float) -> int:
        with self._lock:
            row = self._conn.execute(
                """SELECT COUNT(*) AS c FROM players
                   WHERE group_key=? AND is_phantom=0 AND last_signin_date IS NOT NULL
                     AND charm > ?""",
                (group, charm),
            ).fetchone()
        return row["c"] + 1

    def rank(self, group: str, metric: str, limit: int,
             now_iso: Optional[str] = None,
             active_only: bool = True) -> list[tuple[str, float]]:
        if metric == "coins":
            return [(n, c) for n, c in
                    self.coin_rank(group, limit, active_only)]
        if metric == "charm":
            return self.charm_rank(group, limit, now_iso, active_only)
        raise ValueError("metric must be coins or charm")

    def ledger(self, group: Optional[str], name: Optional[str], kind: str,
               limit: int = 50, before_id: Optional[int] = None,
               since: Optional[str] = None, until: Optional[str] = None,
               actor_only: bool = False) -> list[dict]:
        if kind == "coins":
            table = "coin_ledger"
        elif kind == "charm":
            table = "charm_ledger"
        else:
            raise ValueError("kind must be coins or charm")
        clauses = []
        params: list = []
        if group:
            clauses.append("group_key=?")
            params.append(group)
        if name:
            if actor_only:
                clauses.append("actor=?")
                params.append(name)
            else:
                clauses.append("(actor=? OR counterparty=?)")
                params.extend([name, name])
        if since:
            clauses.append("ts >= ?")
            params.append(since)
        if until:
            clauses.append("ts < ?")
            params.append(until)
        if before_id:
            clauses.append("id < ?")
            params.append(int(before_id))
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        params.append(int(limit))
        with self._lock:
            rows = self._conn.execute(
                f"""SELECT id, group_key, ts, actor, counterparty, amount,
                           reason, balance_after, app_id
                    FROM {table}{where}
                    ORDER BY id DESC LIMIT ?""",
                params,
            ).fetchall()
        return [dict(r) for r in rows]

    def ledger_summary(self, group: str, name: Optional[str], kind: str,
                       since: Optional[str] = None,
                       until: Optional[str] = None,
                       actor_only: bool = True) -> dict:
        if kind == "coins":
            table = "coin_ledger"
        elif kind == "charm":
            table = "charm_ledger"
        else:
            raise ValueError("kind must be coins or charm")
        clauses = ["group_key=?"]
        params: list = [group]
        if name:
            if actor_only:
                clauses.append("actor=?")
                params.append(name)
            else:
                clauses.append("(actor=? OR counterparty=?)")
                params.extend([name, name])
        if since:
            clauses.append("ts >= ?")
            params.append(since)
        if until:
            clauses.append("ts < ?")
            params.append(until)
        where = " WHERE " + " AND ".join(clauses)
        with self._lock:
            totals = self._conn.execute(
                f"""SELECT COUNT(*) AS count,
                           COALESCE(SUM(CASE WHEN amount > 0 THEN amount ELSE 0 END), 0) AS income,
                           COALESCE(SUM(CASE WHEN amount < 0 THEN -amount ELSE 0 END), 0) AS expense,
                           COALESCE(SUM(amount), 0) AS net,
                           MIN(ts) AS first_ts,
                           MAX(ts) AS last_ts
                    FROM {table}{where}""",
                params,
            ).fetchone()
            reasons = self._conn.execute(
                f"""SELECT reason, COUNT(*) AS count,
                           COALESCE(SUM(amount), 0) AS amount
                    FROM {table}{where}
                    GROUP BY reason
                    ORDER BY ABS(SUM(amount)) DESC, COUNT(*) DESC""",
                params,
            ).fetchall()
            apps = self._conn.execute(
                f"""SELECT app_id, COUNT(*) AS count,
                           COALESCE(SUM(amount), 0) AS amount
                    FROM {table}{where}
                    GROUP BY app_id
                    ORDER BY ABS(SUM(amount)) DESC, COUNT(*) DESC""",
                params,
            ).fetchall()
        return {
            "count": totals["count"],
            "income": totals["income"],
            "expense": totals["expense"],
            "net": totals["net"],
            "first_ts": totals["first_ts"],
            "last_ts": totals["last_ts"],
            "reasons": [dict(r) for r in reasons],
            "apps": [dict(r) for r in apps],
        }

    # ---------- daily counters ----------

    def incr_daily(self, group: str, date: str, name: str, action: str,
                   count: int = 1, amount: int = 0) -> None:
        with self._lock:
            self._conn.execute(
                """INSERT INTO daily_counters (group_key, date, name, action, count, amount)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(group_key, date, name, action) DO UPDATE SET
                     count = count + excluded.count,
                     amount = amount + excluded.amount""",
                (group, date, name, action, count, amount),
            )

    def get_daily(self, group: str, date: str, name: str,
                  action: str) -> tuple[int, int]:
        with self._lock:
            row = self._conn.execute(
                "SELECT count, amount FROM daily_counters "
                "WHERE group_key=? AND date=? AND name=? AND action=?",
                (group, date, name, action),
            ).fetchone()
        if row is None:
            return 0, 0
        return row["count"], row["amount"]

    def set_player_field(self, group: str, name: str, field: str, value) -> None:
        if field not in ("last_signin_date", "signin_streak", "last_work_at",
                         "last_rebel_at", "last_interact_at", "last_ransom_at",
                         "last_job_at", "last_rob_at"):
            raise ValueError(f"field not writable: {field}")
        with self._lock:
            self._conn.execute(
                f"UPDATE players SET {field}=? WHERE group_key=? AND name=?",
                (value, group, name),
            )

    # ---------- red packets ----------

    _RED_PACKET_COLS = ("id, group_key, date, total, pieces, remaining_amount, "
                        "remaining_pieces, scheduled_at, created_at, opened_at, status")

    @staticmethod
    def _red_packet(row) -> Optional[RedPacket]:
        if row is None:
            return None
        return RedPacket(**{k: row[k] for k in row.keys()})

    def get_red_packet(self, group: str, date: str) -> Optional[RedPacket]:
        with self._lock:
            row = self._conn.execute(
                f"SELECT {self._RED_PACKET_COLS} FROM red_packets "
                f"WHERE group_key=? AND date=?",
                (group, date)).fetchone()
        return self._red_packet(row)

    def create_red_packet(self, group: str, date: str, total: int, pieces: int,
                          scheduled_at: str, now_iso: str) -> Optional[RedPacket]:
        with self._lock:
            self._conn.execute(
                """INSERT OR IGNORE INTO red_packets
                   (group_key, date, total, pieces, remaining_amount, remaining_pieces,
                    scheduled_at, created_at, status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'scheduled')""",
                (group, date, total, pieces, total, pieces, scheduled_at, now_iso))
        return self.get_red_packet(group, date)

    def open_red_packet(self, packet_id: int, ts_iso: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE red_packets SET status='open', opened_at=? "
                "WHERE id=? AND status='scheduled'",
                (ts_iso, packet_id))

    def close_red_packet(self, packet_id: int) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE red_packets SET status='closed' WHERE id=? AND status!='closed'",
                (packet_id,))

    def get_grab_amount(self, packet_id: int, name: str) -> Optional[int]:
        with self._lock:
            row = self._conn.execute(
                "SELECT amount FROM red_packet_grabs WHERE packet_id=? AND name=?",
                (packet_id, name)).fetchone()
        return None if row is None else row["amount"]

    def take_red_packet(self, group: str, packet_id: int, name: str, amount: int,
                        ts_iso: str) -> int:
        with self.transaction():
            row = self._conn.execute(
                "SELECT remaining_amount, remaining_pieces, status FROM red_packets "
                "WHERE id=?", (packet_id,)).fetchone()
            if row is None or row["status"] != "open" or row["remaining_pieces"] <= 0:
                raise ValueError("red packet closed")
            taken = min(max(1, amount), row["remaining_amount"])
            self._conn.execute(
                "UPDATE red_packets SET remaining_amount=?, remaining_pieces=? WHERE id=?",
                (row["remaining_amount"] - taken, row["remaining_pieces"] - 1,
                 packet_id))
            self._conn.execute(
                "INSERT INTO red_packet_grabs (packet_id, name, amount, ts) "
                "VALUES (?, ?, ?, ?)",
                (packet_id, name, taken, ts_iso))
            self.adjust_coins(group, name, taken, "redpacket", None, ts_iso)
        return taken

    # ---------- marriage ----------

    def set_spouse(self, group: str, name: str, spouse: Optional[str],
                   ts_iso: str, paid: int = 0) -> None:
        with self._lock:
            if spouse is None:
                self._conn.execute(
                    "UPDATE players SET spouse=NULL, married_at=NULL, marriage_paid=0 "
                    "WHERE group_key=? AND name=?",
                    (group, name),
                )
            else:
                self._conn.execute(
                    "UPDATE players SET spouse=?, married_at=?, marriage_paid=? "
                    "WHERE group_key=? AND name=?",
                    (spouse, ts_iso, paid, group, name),
                )

    @staticmethod
    def _proposal(row) -> Optional[Proposal]:
        if row is None:
            return None
        return Proposal(**{k: row[k] for k in row.keys()})

    _PROPOSAL_COLS = "group_key, target, proposer, bride_price, status, created_at, rejected_at"

    def get_proposal(self, group: str, target: str) -> Optional[Proposal]:
        with self._lock:
            row = self._conn.execute(
                f"SELECT {self._PROPOSAL_COLS} FROM proposals "
                "WHERE group_key=? AND target=? AND status='pending'",
                (group, target),
            ).fetchone()
        return self._proposal(row)

    def proposal_by_proposer(self, group: str, proposer: str) -> Optional[Proposal]:
        with self._lock:
            row = self._conn.execute(
                f"SELECT {self._PROPOSAL_COLS} FROM proposals "
                "WHERE group_key=? AND proposer=? AND status='pending'",
                (group, proposer),
            ).fetchone()
        return self._proposal(row)

    def latest_forceable(self, group: str, cutoff_iso: str) -> Optional[Proposal]:
        with self._lock:
            row = self._conn.execute(
                f"SELECT {self._PROPOSAL_COLS} FROM proposals "
                "WHERE group_key=? AND (status='pending' "
                "  OR (status='rejected' AND rejected_at>=?)) "
                "ORDER BY created_at DESC LIMIT 1",
                (group, cutoff_iso),
            ).fetchone()
        return self._proposal(row)

    def latest_pending(self, group: str) -> Optional[Proposal]:
        with self._lock:
            row = self._conn.execute(
                f"SELECT {self._PROPOSAL_COLS} FROM proposals "
                "WHERE group_key=? AND status='pending' "
                "ORDER BY created_at DESC LIMIT 1",
                (group,),
            ).fetchone()
        return self._proposal(row)

    def create_proposal(self, group: str, target: str, proposer: str,
                        bride_price: int, ts_iso: str) -> None:
        with self._lock:
            self._conn.execute(
                """INSERT OR REPLACE INTO proposals
                   (group_key, target, proposer, bride_price, status, created_at, rejected_at)
                   VALUES (?, ?, ?, ?, 'pending', ?, NULL)""",
                (group, target, proposer, bride_price, ts_iso),
            )

    def replace_proposal(self, group: str, target: str, proposer: str,
                         bride_price: int, ts_iso: str) -> None:
        with self._lock:
            self._conn.execute(
                """UPDATE proposals SET proposer=?, bride_price=?, status='pending',
                          created_at=?, rejected_at=NULL
                   WHERE group_key=? AND target=?""",
                (proposer, bride_price, ts_iso, group, target),
            )

    def mark_rejected(self, group: str, target: str, ts_iso: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE proposals SET status='rejected', rejected_at=? "
                "WHERE group_key=? AND target=?",
                (ts_iso, group, target),
            )

    def drop_proposal(self, group: str, target: str) -> None:
        with self._lock:
            self._conn.execute(
                "DELETE FROM proposals WHERE group_key=? AND target=?", (group, target),
            )

    # ---------- divorce requests ----------

    _DIVORCE_COLS = "group_key, target, requester, created_at"

    @staticmethod
    def _divorce(row) -> Optional[DivorceRequest]:
        if row is None:
            return None
        return DivorceRequest(**{k: row[k] for k in row.keys()})

    def get_divorce_request(self, group: str, target: str) -> Optional[DivorceRequest]:
        with self._lock:
            row = self._conn.execute(
                f"SELECT {self._DIVORCE_COLS} FROM divorce_requests "
                "WHERE group_key=? AND target=?",
                (group, target),
            ).fetchone()
        return self._divorce(row)

    def divorce_request_by_requester(self, group: str,
                                     requester: str) -> Optional[DivorceRequest]:
        with self._lock:
            row = self._conn.execute(
                f"SELECT {self._DIVORCE_COLS} FROM divorce_requests "
                "WHERE group_key=? AND requester=?",
                (group, requester),
            ).fetchone()
        return self._divorce(row)

    def create_divorce_request(self, group: str, target: str, requester: str,
                               ts_iso: str) -> None:
        with self._lock:
            self._conn.execute(
                """INSERT OR REPLACE INTO divorce_requests
                   (group_key, target, requester, created_at)
                   VALUES (?, ?, ?, ?)""",
                (group, target, requester, ts_iso),
            )

    def drop_divorce_request(self, group: str, target: str) -> None:
        with self._lock:
            self._conn.execute(
                "DELETE FROM divorce_requests WHERE group_key=? AND target=?",
                (group, target),
            )

    def drop_divorce_requests_between(self, group: str, a: str, b: str) -> None:
        with self._lock:
            self._conn.execute(
                "DELETE FROM divorce_requests WHERE group_key=? AND "
                "((target=? AND requester=?) OR (target=? AND requester=?))",
                (group, a, b, b, a),
            )

    def expire_divorce_requests(self, group: str, now, ttl_seconds: float) -> int:
        if isinstance(now, str):
            now = parse_iso(now)
        with self._lock:
            rows = self._conn.execute(
                "SELECT target, created_at FROM divorce_requests WHERE group_key=?",
                (group,),
            ).fetchall()
        due = [r["target"] for r in rows
               if (now - parse_iso(r["created_at"])).total_seconds() >= ttl_seconds]
        if not due:
            return 0
        with self._lock:
            for target in due:
                self._conn.execute(
                    "DELETE FROM divorce_requests WHERE group_key=? AND target=?",
                    (group, target))
        return len(due)

    def expire_proposals(self, group: str, now, ttl_seconds: float,
                         window_seconds: float) -> dict:
        if isinstance(now, str):
            now = parse_iso(now)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT {self._PROPOSAL_COLS} FROM proposals "
                "WHERE group_key=? AND status IN ('pending', 'rejected')",
                (group,),
            ).fetchall()
        due = []
        for row in rows:
            p = self._proposal(row)
            if p.status == "pending":
                if (now - parse_iso(p.created_at)).total_seconds() >= ttl_seconds:
                    due.append(p)
            elif p.rejected_at and \
                    (now - parse_iso(p.rejected_at)).total_seconds() >= window_seconds:
                due.append(p)
        if not due:
            return {"refunded": [], "removed": 0}
        refunded = []
        ts = now.isoformat(timespec="seconds")
        with self.transaction():
            for p in due:
                if p.status == "pending":
                    self.adjust_coins(group, p.proposer, p.bride_price,
                                      "marriage_refund", p.target, ts)
                    refunded.append({"target": p.target, "proposer": p.proposer,
                                     "amount": p.bride_price})
                self._conn.execute(
                    "DELETE FROM proposals WHERE group_key=? AND target=?",
                    (group, p.target),
                )
        return {"refunded": refunded, "removed": len(due)}

    # ---------- gifts ----------

    def insert_gift_event(self, group: str, ts_iso: str, sender: str, receiver: str,
                          gift_id: str, gift_name: str, count: int,
                          cost: int, charm_gain: float,
                          app_id: str = "social-game") -> None:
        with self._lock:
            self._conn.execute(
                """INSERT INTO gift_events
                   (group_key, ts, sender, receiver, gift_id, gift_name, count,
                    cost, charm_gain, app_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (group, ts_iso, sender, receiver, gift_id, gift_name, count,
                 cost, charm_gain, app_id),
            )
            self._conn.execute(
                """UPDATE players SET total_gift_spent = total_gift_spent + ?,
                                          total_gift_charm = total_gift_charm + ?
                   WHERE group_key=? AND name=?""",
                (cost, charm_gain, group, sender),
            )
            self._conn.execute(
                """UPDATE players SET total_charm_gained = total_charm_gained + ?,
                                          total_gift_charm = total_gift_charm + ?
                   WHERE group_key=? AND name=?""",
                (charm_gain, charm_gain, group, receiver),
            )

    def gift_send_rank(self, group: str, since_iso: str, limit: int) -> list[tuple[str, int]]:
        with self._lock:
            rows = self._conn.execute(
                """SELECT sender, SUM(cost) AS s FROM gift_events
                   WHERE group_key=? AND ts>=?
                   GROUP BY sender ORDER BY s DESC, sender ASC LIMIT ?""",
                (group, since_iso, limit),
            ).fetchall()
        return [(r["sender"], r["s"]) for r in rows]

    def gift_recv_rank(self, group: str, since_iso: str, limit: int) -> list[tuple[str, float]]:
        with self._lock:
            rows = self._conn.execute(
                """SELECT receiver, SUM(charm_gain) AS s FROM gift_events
                   WHERE group_key=? AND ts>=?
                   GROUP BY receiver ORDER BY s DESC, receiver ASC LIMIT ?""",
                (group, since_iso, limit),
            ).fetchall()
        return [(r["receiver"], r["s"]) for r in rows]

    def stats(self) -> dict:
        with self._lock:
            players = self._conn.execute(
                "SELECT COUNT(*) AS c FROM players").fetchone()["c"]
            groups = self._conn.execute(
                "SELECT COUNT(DISTINCT group_key) AS c FROM players").fetchone()["c"]
            coins = self._conn.execute(
                "SELECT COUNT(*) AS c FROM coin_ledger").fetchone()["c"]
            charms = self._conn.execute(
                "SELECT COUNT(*) AS c FROM charm_ledger").fetchone()["c"]
        return {"players": players, "groups": groups,
                "coin_ledger": coins, "charm_ledger": charms}
