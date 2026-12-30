"""标准库客户端：其他应用可直接使用或单文件拷贝。"""
from __future__ import annotations

import http.client
import json
import ssl
import threading
from urllib.parse import urlencode, urlparse


class ClientError(Exception):
    def __init__(self, message: str, status: int = 0, code: str = ""):
        super().__init__(message)
        self.status = status
        self.code = code


class AuthError(ClientError):
    pass


class NotFoundError(LookupError, ClientError):
    pass


class BadRequestError(ValueError, ClientError):
    pass


class ConflictError(ValueError, ClientError):
    pass


class ServerError(ClientError):
    pass


class HttpTransport:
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
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        self._local.conn = None

    def request(self, method: str, path: str, body: dict | None,
                token: str | None) -> tuple[int, dict]:
        headers = {"Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        if token:
            headers["Authorization"] = f"Bearer {token}"
        last_error = None
        for attempt in (0, 1):
            conn = self._connection()
            try:
                conn.request(method, self.prefix + path, body=data,
                             headers=headers)
                response = conn.getresponse()
                raw = response.read()
                status = response.status
                break
            except (ConnectionError, OSError, http.client.HTTPException) as exc:
                last_error = exc
                self._drop()
                if attempt:
                    raise
        else:
            raise last_error  # pragma: no cover - loop always breaks or raises
        payload = json.loads(raw.decode("utf-8")) if raw else {}
        return status, payload

    def close(self) -> None:
        self._drop()


class LocalTransport:
    """同进程调用服务，供测试和模拟器使用。"""

    def __init__(self, service):
        self.service = service

    def request(self, method: str, path: str, body: dict | None,
                token: str | None) -> tuple[int, dict]:
        return self.service.handle_request(method, path, body, token)

    def close(self) -> None:
        pass


class DatabaseClient:
    def __init__(self, transport, token: str):
        self.transport = transport
        self.token = token

    def close(self) -> None:
        self.transport.close()

    def _request(self, method: str, path: str,
                 body: dict | None = None) -> dict:
        status, data = self.transport.request(method, path, body, self.token)
        if status < 400:
            return data
        message = data.get("error") or f"HTTP {status}"
        code = data.get("code") or ""
        if status == 404:
            raise NotFoundError(message, status, code)
        if status == 400:
            raise BadRequestError(message, status, code)
        if status == 409:
            raise ConflictError(message, status, code)
        if status in (401, 403):
            raise AuthError(message, status, code)
        raise ServerError(message, status, code)

    # ---------- economy ----------

    def health(self) -> dict:
        return self._request("GET", "/health")

    def get_player(self, group: str, name: str | None = None,
                   now: str | None = None) -> dict:
        query = urlencode({k: v for k, v in
                           {"group": group, "name": name, "now": now}.items()
                           if v is not None})
        return self._request("GET", f"/api/v1/players?{query}")

    def ensure_player(self, group: str, name: str,
                      ts: str | None = None) -> dict:
        body = {"group": group, "name": name}
        if ts:
            body["ts"] = ts
        return self._request("POST", "/api/v1/players/ensure", body)

    def adjust_coins(self, group: str, name: str, delta: int, reason: str,
                     counterparty: str | None = None,
                     idempotency_key: str | None = None,
                     ts: str | None = None) -> dict:
        body = {"group": group, "name": name, "delta": delta, "reason": reason}
        for key, value in (("counterparty", counterparty),
                           ("idempotency_key", idempotency_key), ("ts", ts)):
            if value is not None:
                body[key] = value
        return self._request("POST", "/api/v1/coins/adjust", body)

    def adjust_charm(self, group: str, name: str, delta: float, reason: str,
                     counterparty: str | None = None,
                     idempotency_key: str | None = None,
                     ts: str | None = None) -> dict:
        body = {"group": group, "name": name, "delta": delta, "reason": reason}
        for key, value in (("counterparty", counterparty),
                           ("idempotency_key", idempotency_key), ("ts", ts)):
            if value is not None:
                body[key] = value
        return self._request("POST", "/api/v1/charm/adjust", body)

    def rewards(self, group: str, name: str, reason: str,
                idempotency_key: str, coins: int = 0, charm: float = 0.0,
                ts: str | None = None) -> dict:
        body = {"group": group, "name": name, "reason": reason,
                "idempotency_key": idempotency_key,
                "coins": coins, "charm": charm}
        if ts:
            body["ts"] = ts
        return self._request("POST", "/api/v1/rewards", body)

    def transfer(self, group: str, source: str, target: str, amount: int,
                 reason: str, idempotency_key: str | None = None,
                 ts: str | None = None) -> dict:
        body = {"group": group, "from": source, "to": target,
                "amount": amount, "reason": reason}
        for key, value in (("idempotency_key", idempotency_key), ("ts", ts)):
            if value is not None:
                body[key] = value
        return self._request("POST", "/api/v1/transfers", body)

    def ranks(self, group: str, metric: str = "coins", limit: int = 10,
              active_only: bool = True, now: str | None = None) -> dict:
        query = urlencode({k: v for k, v in {
            "group": group, "metric": metric, "limit": limit,
            "active_only": "true" if active_only else "false", "now": now,
        }.items() if v is not None})
        return self._request("GET", f"/api/v1/ranks?{query}")

    def ledger(self, group: str | None = None, name: str | None = None,
               kind: str = "coins", limit: int = 50,
               before_id: int | None = None, since: str | None = None,
               until: str | None = None,
               actor_only: bool = False) -> dict:
        query = urlencode({k: v for k, v in {
            "group": group, "name": name, "kind": kind, "limit": limit,
            "before_id": before_id, "since": since, "until": until,
            "actor_only": "true" if actor_only else "false",
        }.items() if v is not None})
        return self._request("GET", f"/api/v1/ledger?{query}")

    def ledger_summary(self, group: str, name: str | None = None,
                       kind: str = "coins", since: str | None = None,
                       until: str | None = None,
                       actor_only: bool = True) -> dict:
        query = urlencode({k: v for k, v in {
            "group": group, "name": name, "kind": kind,
            "since": since, "until": until,
            "actor_only": "true" if actor_only else "false",
        }.items() if v is not None})
        return self._request("GET", f"/api/v1/ledger/summary?{query}")

    # ---------- internal ----------

    def begin_tx(self) -> str:
        return self._request("POST", "/api/v1/internal/tx", {})["tx_id"]

    def call(self, method: str, *args, tx_id: str | None = None,
             **kwargs):
        body = {"method": method, "args": list(args), "kwargs": kwargs}
        if tx_id:
            body["tx_id"] = tx_id
        return self._request("POST", "/api/v1/internal/call", body)["result"]

    def commit(self, tx_id: str) -> dict:
        return self._request("POST", f"/api/v1/internal/tx/{tx_id}/commit", {})

    def rollback(self, tx_id: str) -> dict:
        return self._request("POST", f"/api/v1/internal/tx/{tx_id}/rollback", {})
