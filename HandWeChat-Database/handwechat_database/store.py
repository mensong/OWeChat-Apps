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
from .errors import Conflict, StockError
from .models import DivorceRequest, Player, Proposal, RedPacket
from .util import fmt_iso, parse_iso, round2

_PLAYER_COLS = ("group_key, name, coins, charm, charm_anchor, master, enslaved_at, "
                "is_phantom, created_at, last_seen_at, last_signin_date, signin_streak, "
                "last_work_at, last_rebel_at, last_interact_at, last_ransom_at, "
                "total_charm_gained, total_gift_spent, total_gift_charm, "
                "spouse, married_at, last_job_at, last_rob_at, marriage_paid, "
                "coin_cents")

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
  coin_cents         INTEGER NOT NULL DEFAULT 0,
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

CREATE TABLE IF NOT EXISTS stock_positions (
  group_key TEXT    NOT NULL,
  name      TEXT    NOT NULL,
  code      TEXT    NOT NULL,
  qty       INTEGER NOT NULL DEFAULT 0,
  cost_cents INTEGER NOT NULL DEFAULT 0,
  updated_at TEXT   NOT NULL,
  PRIMARY KEY (group_key, name, code)
);

CREATE TABLE IF NOT EXISTS stock_trades (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  dispatch_id  TEXT,
  group_key    TEXT    NOT NULL,
  name         TEXT    NOT NULL,
  code         TEXT    NOT NULL,
  side         TEXT    NOT NULL CHECK (side IN ('buy', 'sell')),
  qty          INTEGER NOT NULL,
  price_cents  INTEGER NOT NULL,
  amount_cents INTEGER NOT NULL,
  created_at   TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS stock_idempotency (
  key           TEXT PRIMARY KEY,
  app_id        TEXT NOT NULL,
  request_hash  TEXT NOT NULL,
  response_json TEXT NOT NULL,
  created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS stock_rank_snapshots (
  group_key    TEXT    NOT NULL,
  name         TEXT    NOT NULL,
  total_cents  INTEGER NOT NULL,
  captured_at  TEXT    NOT NULL,
  PRIMARY KEY (group_key, name)
);

CREATE TABLE IF NOT EXISTS companies (
  group_key    TEXT    NOT NULL,
  code         TEXT    NOT NULL,
  name         TEXT    NOT NULL,
  owner        TEXT    NOT NULL,
  total_shares INTEGER NOT NULL DEFAULT 1000,
  owner_shares INTEGER NOT NULL DEFAULT 600,
  float_shares INTEGER NOT NULL DEFAULT 400,
  cash_cents   INTEGER NOT NULL,
  price_cents  INTEGER NOT NULL,
  capital_cents INTEGER NOT NULL DEFAULT 50000,
  day_open_price_cents INTEGER NOT NULL DEFAULT 0,
  day_open_date TEXT,
  status       TEXT    NOT NULL DEFAULT 'active'
                       CHECK (status IN ('active', 'delisted')),
  created_at   TEXT    NOT NULL,
  updated_at   TEXT    NOT NULL,
  PRIMARY KEY (group_key, code)
);

CREATE TABLE IF NOT EXISTS company_daily_results (
  group_key         TEXT    NOT NULL,
  code              TEXT    NOT NULL,
  date              TEXT    NOT NULL,
  profit_cents      INTEGER NOT NULL,
  cash_after_cents  INTEGER NOT NULL,
  dividend_cents    INTEGER NOT NULL,
  salary_cents      INTEGER NOT NULL,
  price_after_cents INTEGER NOT NULL,
  created_at        TEXT    NOT NULL,
  PRIMARY KEY (group_key, code, date)
);

CREATE TABLE IF NOT EXISTS company_period_results (
  group_key         TEXT    NOT NULL,
  code              TEXT    NOT NULL,
  period            TEXT    NOT NULL,
  profit_cents      INTEGER NOT NULL,
  cash_after_cents  INTEGER NOT NULL,
  dividend_cents    INTEGER NOT NULL,
  salary_cents      INTEGER NOT NULL,
  cover_cents       INTEGER NOT NULL DEFAULT 0,
  price_after_cents INTEGER NOT NULL,
  created_at        TEXT    NOT NULL,
  PRIMARY KEY (group_key, code, period)
);

CREATE TABLE IF NOT EXISTS company_shareholders (
  group_key TEXT    NOT NULL,
  code      TEXT    NOT NULL,
  name      TEXT    NOT NULL,
  shares    INTEGER NOT NULL,
  updated_at TEXT   NOT NULL,
  PRIMARY KEY (group_key, code, name)
);

CREATE TABLE IF NOT EXISTS company_events (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  group_key   TEXT    NOT NULL,
  code        TEXT    NOT NULL,
  date        TEXT    NOT NULL,
  event_type  TEXT    NOT NULL,
  amount_cents INTEGER NOT NULL,
  created_at  TEXT    NOT NULL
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
CREATE INDEX IF NOT EXISTS idx_stock_trades_group
  ON stock_trades(group_key, name, created_at);
CREATE INDEX IF NOT EXISTS idx_stock_trades_code
  ON stock_trades(group_key, code, created_at);
CREATE INDEX IF NOT EXISTS idx_companies_owner
  ON companies(group_key, owner, status);
CREATE INDEX IF NOT EXISTS idx_company_events_code
  ON company_events(group_key, code, date);
CREATE INDEX IF NOT EXISTS idx_company_period_results_code
  ON company_period_results(group_key, code, period);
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
                self._migrate_stock_codes()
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
        add("players", "coin_cents", "coin_cents INTEGER NOT NULL DEFAULT 0")
        # 兼容旧库：金币分精度以 coins*100 回填，可重复执行。
        self._conn.execute(
            "UPDATE players SET coin_cents = coins * 100 "
            "WHERE coin_cents IS NULL OR (coin_cents = 0 AND coins > 0)")
        add("companies", "capital_cents",
            "capital_cents INTEGER NOT NULL DEFAULT 50000")
        add("companies", "day_open_price_cents",
            "day_open_price_cents INTEGER NOT NULL DEFAULT 0")
        add("companies", "day_open_date", "day_open_date TEXT")
        # 旧按日结算结果并入按小时周期表，保留历史。
        self._conn.execute(
            """INSERT OR IGNORE INTO company_period_results
               (group_key, code, period, profit_cents, cash_after_cents,
                dividend_cents, salary_cents, cover_cents,
                price_after_cents, created_at)
               SELECT group_key, code, date, profit_cents, cash_after_cents,
                      dividend_cents, salary_cents, 0, price_after_cents,
                      created_at
               FROM company_daily_results""")

    def _migrate_stock_codes(self) -> None:
        """把旧的长代码迁移为短代码：MOCK001→F001，C0001→C001。"""
        with self.transaction():
            self._conn.execute(
                "UPDATE OR IGNORE stock_positions "
                "SET code='F'||substr(code, 5) WHERE code LIKE 'MOCK%'")
            self._conn.execute(
                "UPDATE stock_trades "
                "SET code='F'||substr(code, 5) WHERE code LIKE 'MOCK%'")
            rows = self._conn.execute(
                "SELECT group_key, code FROM companies "
                "WHERE code LIKE 'C%' AND length(code) > 4").fetchall()
            for row in rows:
                old = row["code"]
                try:
                    number = int(old[1:])
                except ValueError:
                    continue
                new = f"C{number:03d}"
                if new == old:
                    continue
                exists = self._conn.execute(
                    "SELECT 1 FROM companies WHERE group_key=? AND code=?",
                    (row["group_key"], new)).fetchone()
                if exists is not None:
                    continue
                for table in ("company_shareholders", "company_daily_results",
                              "company_period_results", "company_events",
                              "stock_positions", "stock_trades"):
                    self._conn.execute(
                        f"UPDATE OR IGNORE {table} SET code=? "
                        f"WHERE group_key=? AND code=?",
                        (new, row["group_key"], old))
                self._conn.execute(
                    "UPDATE companies SET code=? WHERE group_key=? AND code=?",
                    (new, row["group_key"], old))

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
        kwargs = {k: row[k] for k in row.keys()}
        kwargs["coin_cents"] = kwargs.get("coin_cents") or 0
        return Player(**kwargs)

    def _insert_player(self, group: str, name: str, now_iso: str,
                       phantom: int) -> None:
        s = self._settings
        self._conn.execute(
            """INSERT OR IGNORE INTO players
               (group_key, name, coins, coin_cents, charm, charm_anchor,
                is_phantom, created_at, last_seen_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (group, name, s["initial_coins"], int(s["initial_coins"]) * 100,
             float(s["charm_base"]), now_iso, phantom, now_iso, now_iso,
             now_iso),
        )

    def ensure_player(self, group: str, name: str, now_iso: str,
                      phantom: int = 0) -> Player:
        """不存在则按服务端初始值创建；已存在则原样返回。"""
        with self._lock:
            self._conn.execute(
                """INSERT OR IGNORE INTO players
                   (group_key, name, coins, coin_cents, charm, charm_anchor,
                    is_phantom, created_at, last_seen_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (group, name, self._settings["initial_coins"],
                 int(self._settings["initial_coins"]) * 100,
                 float(self._settings["charm_base"]), now_iso, phantom,
                 now_iso, now_iso, now_iso),
            )
        return self.get_player(group, name)

    def upsert_player(self, group: str, name: str, now_iso: str) -> Player:
        with self._lock:
            self._conn.execute(
                """INSERT INTO players
                   (group_key, name, coins, coin_cents, charm, charm_anchor,
                    is_phantom, created_at, last_seen_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
                   ON CONFLICT(group_key, name) DO UPDATE SET
                     last_seen_at = excluded.last_seen_at,
                     is_phantom = 0,
                     updated_at = excluded.updated_at""",
                (group, name, self._settings["initial_coins"],
                 int(self._settings["initial_coins"]) * 100,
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
                "UPDATE players SET coins=?, coin_cents=?, updated_at=? "
                "WHERE group_key=? AND name=?",
                (value, value * 100, ts_iso, group, name),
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
                "SELECT coins, coin_cents FROM players "
                "WHERE group_key=? AND name=?",
                (group, name),
            ).fetchone()
            if row is None:
                raise LookupError(f"player not found: {name}")
            cents = self._cents_of(row)
            new_cents = cents + delta * 100
            if new_cents < 0:
                raise ValueError(f"insufficient coins for {name}")
            new_balance = new_cents // 100
            self._conn.execute(
                "UPDATE players SET coins=?, coin_cents=?, updated_at=? "
                "WHERE group_key=? AND name=?",
                (new_balance, new_cents, ts_iso, group, name),
            )
            self._insert_coin_ledger(
                group, ts_iso, name, counterparty, delta, reason, new_balance,
                app_id, idempotency_key)
        return new_balance

    @staticmethod
    def _cents_of(row) -> int:
        cents = row["coin_cents"] if "coin_cents" in row.keys() else None
        return int(cents) if cents is not None else int(row["coins"]) * 100

    def credit_coin_cents(self, group: str, name: str, delta_cents: int,
                          reason: str, counterparty: Optional[str],
                          ts_iso: str, app_id: str,
                          idempotency_key: Optional[str] = None) -> int:
        """按分增减金币，返回新的分余额；余额不足时抛 ValueError。"""
        delta_cents = int(delta_cents)
        with self.transaction():
            row = self._conn.execute(
                "SELECT coins, coin_cents FROM players "
                "WHERE group_key=? AND name=?",
                (group, name),
            ).fetchone()
            if row is None:
                raise LookupError(f"player not found: {name}")
            new_cents = self._cents_of(row) + delta_cents
            if new_cents < 0:
                raise StockError("INSUFFICIENT_COINS", "金币不足")
            new_balance = new_cents // 100
            self._conn.execute(
                "UPDATE players SET coins=?, coin_cents=?, updated_at=? "
                "WHERE group_key=? AND name=?",
                (new_balance, new_cents, ts_iso, group, name),
            )
            amount = self._cents_to_coins(delta_cents)
            if amount:
                self._insert_coin_ledger(
                    group, ts_iso, name, counterparty, amount, reason,
                    new_balance, app_id, idempotency_key)
        return new_cents

    @staticmethod
    def _cents_to_coins(delta_cents: int) -> int:
        """把分金额换算成整金币流水，向零取整。"""
        if delta_cents >= 0:
            return delta_cents // 100
        return -((-delta_cents) // 100)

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

    # ---------- stock ----------

    def has_coin_ledger_key(self, app_id: str, key: str) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM coin_ledger WHERE app_id=? AND idempotency_key=? "
                "LIMIT 1",
                (app_id, key),
            ).fetchone()
        return row is not None

    def get_stock_idempotent(self, key: str) -> Optional[dict]:
        with self._lock:
            row = self._conn.execute(
                "SELECT app_id, request_hash, response_json, created_at "
                "FROM stock_idempotency WHERE key=?",
                (key,),
            ).fetchone()
        return None if row is None else dict(row)

    def put_stock_idempotent(self, key: str, app_id: str, request_hash: str,
                             response: dict, ts_iso: str) -> None:
        with self._lock:
            self._conn.execute(
                """INSERT INTO stock_idempotency
                   (key, app_id, request_hash, response_json, created_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(key) DO NOTHING""",
                (key, app_id, request_hash,
                 json.dumps(response, ensure_ascii=False, sort_keys=True),
                 ts_iso),
            )

    def get_stock_position(self, group: str, name: str,
                           code: str) -> Optional[dict]:
        with self._lock:
            row = self._conn.execute(
                "SELECT code, qty, cost_cents, updated_at FROM stock_positions "
                "WHERE group_key=? AND name=? AND code=?",
                (group, name, code),
            ).fetchone()
        return None if row is None else dict(row)

    def list_stock_positions(self, group: str, name: str) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT code, qty, cost_cents, updated_at FROM stock_positions "
                "WHERE group_key=? AND name=? AND qty > 0 ORDER BY code",
                (group, name),
            ).fetchall()
        return [dict(r) for r in rows]

    def list_group_stock_accounts(self, group: str) -> list[dict]:
        with self._lock:
            players = self._conn.execute(
                "SELECT name, coins, coin_cents FROM players "
                "WHERE group_key=? AND is_phantom=0 ORDER BY name",
                (group,),
            ).fetchall()
            positions = self._conn.execute(
                "SELECT name, code, qty, cost_cents FROM stock_positions "
                "WHERE group_key=? AND qty > 0 ORDER BY code",
                (group,),
            ).fetchall()
        by_name: dict[str, list[dict]] = {}
        for row in positions:
            by_name.setdefault(row["name"], []).append(
                {"code": row["code"], "qty": row["qty"],
                 "cost_cents": row["cost_cents"]})
        return [{
            "name": p["name"],
            "coins": p["coins"],
            "coin_cents": self._cents_of(p),
            "positions": by_name.get(p["name"], []),
        } for p in players]

    def count_stock_trades(self, group: str, name: str, date: str) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS c FROM stock_trades "
                "WHERE group_key=? AND name=? AND substr(created_at, 1, 10)=?",
                (group, name, date),
            ).fetchone()
        return row["c"]

    def stock_coin_rank_position(self, group: str, cents: int) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS c FROM players "
                "WHERE group_key=? AND is_phantom=0 AND coin_cents > ?",
                (group, cents),
            ).fetchone()
        return row["c"] + 1

    def apply_stock_trade(self, group: str, name: str, code: str, side: str,
                          qty: int, price_cents: int,
                          dispatch_id: Optional[str], ts_iso: str,
                          app_id: str,
                          company_code: Optional[str] = None,
                          impact_cents: Optional[int] = None,
                          owner_impact_cents: Optional[int] = None) -> dict:
        """单事务内完成成交、持仓与金币变动；返回新余额和持仓。"""
        with self.transaction():
            player = self._conn.execute(
                "SELECT coins, coin_cents FROM players "
                "WHERE group_key=? AND name=?",
                (group, name),
            ).fetchone()
            if player is None:
                raise LookupError(f"player not found: {name}")
            cents = self._cents_of(player)
            pos = self.get_stock_position(group, name, code)
            qty0 = pos["qty"] if pos else 0
            cost0 = pos["cost_cents"] if pos else 0
            amount = qty * price_cents
            owner_qty = 0
            float_qty = qty

            if side == "buy":
                if cents < amount:
                    raise StockError("INSUFFICIENT_COINS", "金币不足")
                if company_code:
                    company = self._company_row(group, company_code)
                    if company is None:
                        raise StockError("UNKNOWN_CODE", "股票不存在")
                    if company["status"] != "active":
                        raise StockError("COMPANY_DELISTED", "公司已退市")
                    if company["float_shares"] < qty:
                        raise StockError("INSUFFICIENT_FLOAT", "流通股不足")
                    impact = impact_cents if impact_cents is not None \
                        else max(1, int(price_cents) * 5 // 1000)
                    self._conn.execute(
                        "UPDATE companies SET float_shares=float_shares-?, "
                        "price_cents=?, updated_at=? "
                        "WHERE group_key=? AND code=?",
                        (qty, int(price_cents) + impact, ts_iso, group,
                         company_code),
                    )
                new_cents = cents - amount
                new_qty = qty0 + qty
                new_cost = cost0 + amount
            elif side == "sell":
                owner_qty = 0
                float_qty = qty
                impact = impact_cents
                if company_code:
                    company = self._company_row(group, company_code)
                    if company is None:
                        raise StockError("UNKNOWN_CODE", "股票不存在")
                    if company["status"] != "active":
                        raise StockError("COMPANY_DELISTED", "公司已退市")
                    if qty0 < qty:
                        if company["owner"] != name:
                            raise StockError(
                                "INSUFFICIENT_POSITION", "持仓不足")
                        owner_qty = qty - qty0
                        if owner_qty > int(company["owner_shares"]):
                            raise StockError(
                                "INSUFFICIENT_POSITION",
                                f"持仓不足：流通股 {qty0} 股，"
                                f"老板股 {company['owner_shares']} 股")
                        float_qty = qty0
                        impact = owner_impact_cents
                    else:
                        float_qty = qty
                    if impact is None:
                        impact = max(1, int(price_cents) * 5 // 1000)
                    new_price = max(1, int(price_cents) - impact)
                    self._conn.execute(
                        """UPDATE companies
                           SET owner_shares=owner_shares-?,
                               float_shares=float_shares+?,
                               price_cents=?, updated_at=?
                           WHERE group_key=? AND code=?""",
                        (owner_qty, qty, new_price, ts_iso, group,
                         company_code),
                    )
                    if owner_qty > 0:
                        holder = self._conn.execute(
                            "SELECT shares FROM company_shareholders "
                            "WHERE group_key=? AND code=? AND name=?",
                            (group, company_code, name),
                        ).fetchone()
                        if holder is not None:
                            shares = int(holder["shares"]) - owner_qty
                            if shares <= 0:
                                self._conn.execute(
                                    "DELETE FROM company_shareholders "
                                    "WHERE group_key=? AND code=? AND name=?",
                                    (group, company_code, name),
                                )
                            else:
                                self._conn.execute(
                                    "UPDATE company_shareholders "
                                    "SET shares=?, updated_at=? "
                                    "WHERE group_key=? AND code=? AND name=?",
                                    (shares, ts_iso, group, company_code,
                                     name),
                                )
                elif qty0 < qty:
                    raise StockError("INSUFFICIENT_POSITION", "持仓不足")
                new_cents = cents + amount
                new_qty = qty0 - float_qty
                new_cost = 0 if new_qty == 0 else cost0 * new_qty // qty0
            else:
                raise ValueError("side must be buy or sell")

            new_coins = new_cents // 100
            self._conn.execute(
                "UPDATE players SET coins=?, coin_cents=?, updated_at=? "
                "WHERE group_key=? AND name=?",
                (new_coins, new_cents, ts_iso, group, name),
            )
            if new_qty <= 0:
                self._conn.execute(
                    "DELETE FROM stock_positions "
                    "WHERE group_key=? AND name=? AND code=?",
                    (group, name, code),
                )
            else:
                self._conn.execute(
                    """INSERT INTO stock_positions
                       (group_key, name, code, qty, cost_cents, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?)
                       ON CONFLICT(group_key, name, code) DO UPDATE SET
                         qty=excluded.qty,
                         cost_cents=excluded.cost_cents,
                         updated_at=excluded.updated_at""",
                    (group, name, code, new_qty, new_cost, ts_iso),
                )
            self._conn.execute(
                """INSERT INTO stock_trades
                   (dispatch_id, group_key, name, code, side, qty,
                    price_cents, amount_cents, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (dispatch_id, group, name, code, side, qty, price_cents,
                 amount, ts_iso),
            )
            self._insert_coin_ledger(
                group, ts_iso, name, None,
                -self._cents_to_coins(amount) if side == "buy"
                else self._cents_to_coins(amount),
                "stock_buy" if side == "buy" else "stock_sell",
                new_coins, app_id, None)
            position = None
            if new_qty > 0:
                position = {"code": code, "qty": new_qty,
                            "cost_cents": new_cost}
            trade = {"side": side, "qty": qty,
                     "price_cents": price_cents,
                     "amount_cents": amount,
                     "owner_qty": owner_qty,
                     "float_qty": float_qty}
            if company_code:
                trade["company"] = dict(
                    self._company_row(group, company_code))
        return {"trade": trade,
                "player": {"coins": new_coins, "coin_cents": new_cents},
                "position": position}

    def save_stock_rank_snapshot(self, group: str, rows: list[dict],
                                 ts_iso: str) -> int:
        with self.transaction():
            self._conn.execute(
                "DELETE FROM stock_rank_snapshots WHERE group_key=?", (group,))
            for row in rows:
                self._conn.execute(
                    """INSERT INTO stock_rank_snapshots
                       (group_key, name, total_cents, captured_at)
                       VALUES (?, ?, ?, ?)""",
                    (group, row["name"], int(row["total_cents"]), ts_iso),
                )
        return len(rows)

    def stock_ranks(self, group: str, limit: int) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                """SELECT name, total_cents, captured_at
                   FROM stock_rank_snapshots WHERE group_key=?
                   ORDER BY total_cents DESC, name ASC LIMIT ?""",
                (group, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    # ---------- companies ----------

    def _company_row(self, group: str, code: str):
        return self._conn.execute(
            "SELECT group_key, code, name, owner, total_shares, owner_shares, "
            "float_shares, cash_cents, price_cents, capital_cents, "
            "day_open_price_cents, day_open_date, status, created_at, "
            "updated_at FROM companies WHERE group_key=? AND code=?",
            (group, code),
        ).fetchone()

    def get_company(self, group: str, code: str) -> Optional[dict]:
        with self._lock:
            row = self._company_row(group, code)
        return None if row is None else dict(row)

    def update_company_prices(self, group: str, rows: list[dict],
                              ts_iso: str) -> int:
        with self.transaction():
            updated = 0
            for row in rows:
                cursor = self._conn.execute(
                    "UPDATE companies SET price_cents=?, updated_at=? "
                    "WHERE group_key=? AND code=? AND status='active'",
                    (int(row["price_cents"]), ts_iso, group,
                     str(row["code"])),
                )
                updated += cursor.rowcount
        return updated

    def list_companies(self, group: str, active_only: bool = False) -> list[dict]:
        where = "group_key=?"
        if active_only:
            where += " AND status='active'"
        with self._lock:
            rows = self._conn.execute(
                f"""SELECT group_key, code, name, owner, total_shares,
                           owner_shares, float_shares, cash_cents, price_cents,
                           capital_cents, day_open_price_cents, day_open_date,
                           status, created_at, updated_at
                    FROM companies WHERE {where}
                    ORDER BY price_cents DESC, code ASC""",
                (group,),
            ).fetchall()
        return [dict(r) for r in rows]

    def find_company_by_owner(self, group: str,
                              owner: str) -> Optional[dict]:
        with self._lock:
            row = self._conn.execute(
                """SELECT group_key, code, name, owner, total_shares,
                          owner_shares, float_shares, cash_cents, price_cents,
                          capital_cents, day_open_price_cents, day_open_date,
                          status, created_at, updated_at
                   FROM companies
                   WHERE group_key=? AND owner=? AND status='active'
                   ORDER BY code LIMIT 1""",
                (group, owner),
            ).fetchone()
        return None if row is None else dict(row)

    def next_company_code(self, group: str) -> str:
        with self._lock:
            rows = self._conn.execute(
                "SELECT code FROM companies WHERE group_key=?", (group,)
            ).fetchall()
        highest = 0
        for row in rows:
            try:
                highest = max(highest, int(row["code"][1:]))
            except (TypeError, ValueError):
                continue
        return f"C{highest + 1:03d}"

    def create_company(self, group: str, owner: str, name: str,
                       capital_cents: int, cash_cents: int,
                       ts_iso: str, app_id: str) -> dict:
        if capital_cents <= 0 or not 0 <= cash_cents <= capital_cents:
            raise ValueError("invalid company capital")
        with self.transaction():
            if self.find_company_by_owner(group, owner) is not None:
                raise StockError("COMPANY_LIMIT", "每群每人限 1 家公司")
            player = self._conn.execute(
                "SELECT coin_cents, coins FROM players "
                "WHERE group_key=? AND name=?",
                (group, owner),
            ).fetchone()
            if player is None or self._cents_of(player) < capital_cents:
                raise StockError("INSUFFICIENT_COINS", "金币不足")
            code = self.next_company_code(group)
            self.credit_coin_cents(
                group, owner, -capital_cents, "company_register", None,
                ts_iso, app_id)
            self._conn.execute(
                """INSERT INTO companies
                   (group_key, code, name, owner, total_shares, owner_shares,
                    float_shares, cash_cents, price_cents, capital_cents,
                    day_open_price_cents, day_open_date, status,
                    created_at, updated_at)
                   VALUES (?, ?, ?, ?, 1000, 600, 400, ?, 100, ?, 100, ?,
                           'active', ?, ?)""",
                (group, code, name, owner, cash_cents, capital_cents,
                 ts_iso[:10], ts_iso, ts_iso),
            )
            self._conn.execute(
                """INSERT INTO company_shareholders
                   (group_key, code, name, shares, updated_at)
                   VALUES (?, ?, ?, 600, ?)""",
                (group, code, owner, ts_iso),
            )
            row = self._company_row(group, code)
        return dict(row)

    def list_company_shareholders(self, group: str,
                                  code: str) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                """SELECT name, shares FROM company_shareholders
                   WHERE group_key=? AND code=? ORDER BY shares DESC, name""",
                (group, code),
            ).fetchall()
        return [dict(r) for r in rows]

    def list_company_position_holders(self, group: str,
                                      code: str) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                """SELECT name, qty FROM stock_positions
                   WHERE group_key=? AND code=? AND qty > 0
                   ORDER BY name""",
                (group, code),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_company_period_result(self, group: str, code: str,
                                  period: str) -> Optional[dict]:
        with self._lock:
            row = self._conn.execute(
                """SELECT group_key, code, period, profit_cents,
                          cash_after_cents, dividend_cents, salary_cents,
                          cover_cents, price_after_cents, created_at
                   FROM company_period_results
                   WHERE group_key=? AND code=? AND period=?""",
                (group, code, period),
            ).fetchone()
        return None if row is None else dict(row)

    def recent_company_daily_totals(self, group: str, code: str,
                                    days: int = 3) -> list[int]:
        with self._lock:
            rows = self._conn.execute(
                """SELECT substr(period, 1, 10) AS day,
                          SUM(profit_cents) AS profit
                   FROM company_period_results
                   WHERE group_key=? AND code=?
                   GROUP BY day ORDER BY day DESC LIMIT ?""",
                (group, code, days),
            ).fetchall()
        return [r["profit"] for r in rows]

    def recent_company_results(self, group: str, code: str,
                               limit: int = 3) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                """SELECT period, profit_cents, cash_after_cents,
                          dividend_cents, salary_cents, cover_cents,
                          price_after_cents
                   FROM company_period_results
                   WHERE group_key=? AND code=?
                   ORDER BY period DESC LIMIT ?""",
                (group, code, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def sum_company_cover_today(self, group: str, code: str,
                                date: str) -> int:
        with self._lock:
            row = self._conn.execute(
                """SELECT COALESCE(SUM(cover_cents), 0) AS total
                   FROM company_period_results
                   WHERE group_key=? AND code=? AND substr(period, 1, 10)=?""",
                (group, code, date),
            ).fetchone()
        return int(row["total"])

    def apply_company_period_settlement(
            self, group: str, code: str, period: str, date: str,
            profit_cents: int, cash_after_cents: int,
            dividend_cents: int, salary_cents: int, cover_cents: int,
            price_after_cents: int, day_open_price_cents: int,
            ts_iso: str) -> None:
        with self.transaction():
            self._conn.execute(
                """UPDATE companies
                   SET cash_cents=?, price_cents=?, day_open_price_cents=?,
                       day_open_date=?, updated_at=?
                   WHERE group_key=? AND code=?""",
                (cash_after_cents, price_after_cents, day_open_price_cents,
                 date, ts_iso, group, code),
            )
            self._conn.execute(
                """INSERT INTO company_period_results
                   (group_key, code, period, profit_cents, cash_after_cents,
                    dividend_cents, salary_cents, cover_cents,
                    price_after_cents, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(group_key, code, period) DO UPDATE SET
                     profit_cents=excluded.profit_cents,
                     cash_after_cents=excluded.cash_after_cents,
                     dividend_cents=excluded.dividend_cents,
                     salary_cents=excluded.salary_cents,
                     cover_cents=excluded.cover_cents,
                     price_after_cents=excluded.price_after_cents""",
                (group, code, period, profit_cents, cash_after_cents,
                 dividend_cents, salary_cents, cover_cents,
                 price_after_cents, ts_iso),
            )

    def insert_company_event(self, group: str, code: str, date: str,
                             event_type: str, amount_cents: int,
                             ts_iso: str) -> None:
        with self._lock:
            self._conn.execute(
                """INSERT INTO company_events
                   (group_key, code, date, event_type, amount_cents, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (group, code, date, event_type, amount_cents, ts_iso),
            )

    def delist_company(self, group: str, code: str, ts_iso: str,
                       app_id: str) -> dict:
        with self.transaction():
            company = self._company_row(group, code)
            if company is None:
                raise StockError("UNKNOWN_CODE", "公司不存在")
            if company["status"] == "delisted":
                return {"company": dict(company), "liquidated": []}
            price = company["price_cents"]
            rows = self._conn.execute(
                "SELECT name, qty, cost_cents FROM stock_positions "
                "WHERE group_key=? AND code=? AND qty > 0",
                (group, code),
            ).fetchall()
            liquidated = []
            for row in rows:
                amount = row["qty"] * price
                self.credit_coin_cents(
                    group, row["name"], amount, "company_delist", code,
                    ts_iso, app_id)
                self._conn.execute(
                    """INSERT INTO stock_trades
                       (dispatch_id, group_key, name, code, side, qty,
                        price_cents, amount_cents, created_at)
                       VALUES (NULL, ?, ?, ?, 'sell', ?, ?, ?, ?)""",
                    (group, row["name"], code, row["qty"], price, amount,
                     ts_iso),
                )
                self._conn.execute(
                    "DELETE FROM stock_positions "
                    "WHERE group_key=? AND name=? AND code=?",
                    (group, row["name"], code),
                )
                liquidated.append({"name": row["name"], "qty": row["qty"],
                                   "price_cents": price,
                                   "amount_cents": amount})
            self._conn.execute(
                "UPDATE companies SET status='delisted', updated_at=? "
                "WHERE group_key=? AND code=?",
                (ts_iso, group, code),
            )
            company = self._company_row(group, code)
        return {"company": dict(company), "liquidated": liquidated}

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
            stock_positions = self._conn.execute(
                "SELECT COUNT(*) AS c FROM stock_positions").fetchone()["c"]
            stock_trades = self._conn.execute(
                "SELECT COUNT(*) AS c FROM stock_trades").fetchone()["c"]
            companies = self._conn.execute(
                "SELECT COUNT(*) AS c FROM companies "
                "WHERE status='active'").fetchone()["c"]
            stock_welcome = self._conn.execute(
                "SELECT COUNT(*) AS c FROM coin_ledger "
                "WHERE reason='stock_welcome'").fetchone()["c"]
        return {"players": players, "groups": groups,
                "coin_ledger": coins, "charm_ledger": charms,
                "stock_positions": stock_positions,
                "stock_trades": stock_trades,
                "companies": companies,
                "stock_welcome": stock_welcome}
