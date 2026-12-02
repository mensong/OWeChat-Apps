# -*- coding: utf-8 -*-
"""HandWeChat-Database 公共经济 API 的最小客户端与本地每日额度记录。"""

from __future__ import annotations

import http.client
import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode, urlparse


class WalletError(RuntimeError):
    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


class DatabaseWallet:
    """只使用数据服务的公共 API（需要 economy 权限）。"""

    def __init__(self, base_url: str, token: str = "", timeout: float = 5.0):
        parsed = urlparse(base_url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise WalletError(f"invalid database url: {base_url}")
        self.scheme = parsed.scheme
        self.host = parsed.hostname
        self.port = parsed.port or (443 if parsed.scheme == "https" else 80)
        self.prefix = parsed.path.rstrip("/")
        self.token = token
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

    def _request(self, method: str, path: str,
                 body: dict | None = None) -> dict:
        headers = {"Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        raw = b""
        status = 0
        for attempt in (0, 1):
            try:
                conn = self._connection()
                conn.request(method, self.prefix + path, body=data,
                             headers=headers)
                response = conn.getresponse()
                raw = response.read()
                status = response.status
                break
            except (ConnectionError, OSError, http.client.HTTPException) as exc:
                self._drop()
                if attempt:
                    raise WalletError(
                        f"database unavailable: {exc}") from exc
        try:
            payload = json.loads(raw.decode("utf-8")) if raw else {}
        except (json.JSONDecodeError, UnicodeDecodeError):
            payload = {}
        if status >= 400:
            message = payload.get("error") or f"HTTP {status}"
            raise WalletError(message, status)
        return payload

    def ensure_player(self, group: str, name: str,
                      ts: str | None = None) -> dict:
        body = {"group": group, "name": name}
        if ts:
            body["ts"] = ts
        return self._request("POST", "/api/v1/players/ensure", body)["player"]

    def get_player(self, group: str, name: str) -> dict | None:
        query = urlencode({"group": group, "name": name})
        try:
            return self._request("GET", f"/api/v1/players?{query}")["player"]
        except WalletError as exc:
            if exc.status == 404:
                return None
            raise

    def adjust_coins(self, group: str, name: str, delta: int, reason: str,
                     ts: str | None = None) -> dict:
        body = {"group": group, "name": name, "delta": delta,
                "reason": reason}
        if ts:
            body["ts"] = ts
        return self._request("POST", "/api/v1/coins/adjust", body)


class DailyAwardStore:
    """本地记录每日已发聊天金币，进程重启后上限判断仍然有效。"""

    def __init__(self, path: str | Path):
        db_path = Path(path)
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        with self._lock:
            self._conn.execute(
                """CREATE TABLE IF NOT EXISTS daily_award (
                       group_key TEXT NOT NULL,
                       date TEXT NOT NULL,
                       name TEXT NOT NULL,
                       amount INTEGER NOT NULL,
                       PRIMARY KEY (group_key, date, name)
                   )"""
            )
            self._conn.commit()

    def get(self, group: str, date: str, name: str) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT amount FROM daily_award "
                "WHERE group_key=? AND date=? AND name=?",
                (group, date, name),
            ).fetchone()
        return int(row[0]) if row else 0

    def add(self, group: str, date: str, name: str, amount: int) -> None:
        with self._lock:
            self._conn.execute(
                """INSERT INTO daily_award (group_key, date, name, amount)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(group_key, date, name) DO UPDATE SET
                     amount = amount + excluded.amount""",
                (group, date, name, amount),
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()


def iso_now(now: datetime | None = None) -> str:
    return (now or datetime.now()).isoformat(timespec="seconds")
