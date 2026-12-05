"""数据库 HTTP 客户端：唯一 HTTP 出口，统一超时与结构化错误。"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request


class DbError(Exception):
    def __init__(self, message: str, error_code: str = "DB_ERROR",
                 status: int = 0):
        super().__init__(message)
        self.message = message
        self.error_code = error_code
        self.status = status


class DbUnavailable(DbError):
    def __init__(self, message: str):
        super().__init__(message, "DB_UNAVAILABLE", 0)


class DbClient:
    def __init__(self, base_url: str, token: str, timeout: float = 1.5):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = float(timeout)

    # ---------- transport ----------

    def _request(self, method: str, path: str, body: dict | None = None,
                 params: dict | None = None) -> dict:
        url = self.base_url + path
        if params:
            clean = {k: v for k, v in params.items() if v is not None}
            if clean:
                url += "?" + urllib.parse.urlencode(clean)
        data = None
        headers = {"Accept": "application/json"}
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        request = urllib.request.Request(url, data=data, method=method,
                                         headers=headers)
        try:
            with urllib.request.urlopen(request,
                                        timeout=self.timeout) as response:
                status = response.status
                raw = response.read()
        except urllib.error.HTTPError as exc:
            status = exc.code
            raw = exc.read()
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise DbUnavailable(f"database unavailable: {exc}") from exc
        try:
            payload = json.loads(raw.decode("utf-8")) if raw else {}
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise DbError(f"invalid database response (HTTP {status})",
                          "DB_BAD_RESPONSE", status)
        if not isinstance(payload, dict):
            raise DbError("invalid database response", "DB_BAD_RESPONSE", status)
        if status >= 400 or payload.get("ok") is False:
            raise DbError(
                str(payload.get("message") or payload.get("error")
                    or f"HTTP {status}"),
                str(payload.get("error_code") or payload.get("code")
                    or "DB_ERROR"),
                status,
            )
        return payload

    # ---------- accounts ----------

    def ensure_player(self, group: str, name: str, ts: str) -> dict:
        return self._request("POST", "/api/v1/players/ensure",
                             {"group": group, "name": name, "ts": ts})

    def adjust_coins(self, group: str, name: str, delta: int, reason: str,
                     idempotency_key: str, ts: str) -> dict:
        return self._request("POST", "/api/v1/coins/adjust", {
            "group": group, "name": name, "delta": delta, "reason": reason,
            "idempotency_key": idempotency_key, "ts": ts})

    def ensure_account(self, group: str, name: str,
                       ts: str | None = None) -> dict:
        body = {"group": group, "name": name}
        if ts:
            body["ts"] = ts
        return self._request("POST", "/api/v1/stock/accounts/ensure", body)

    def account(self, group: str, name: str) -> dict:
        return self._request("GET", "/api/v1/stock/accounts",
                             params={"group": group, "name": name})

    def accounts(self, group: str) -> dict:
        return self._request("GET", "/api/v1/stock/accounts",
                             params={"group": group})

    # ---------- trading ----------

    def trade(self, group: str, name: str, code: str, side: str, qty: int,
              price_cents: int, dispatch_id: str,
              idempotency_key: str, ts: str,
              impact_cents: int | None = None,
              owner_impact_cents: int | None = None) -> dict:
        body = {
            "group": group, "name": name, "code": code, "side": side,
            "qty": qty, "price_cents": price_cents,
            "dispatch_id": dispatch_id,
            "idempotency_key": idempotency_key, "ts": ts}
        if impact_cents is not None:
            body["impact_cents"] = impact_cents
        if owner_impact_cents is not None:
            body["owner_impact_cents"] = owner_impact_cents
        return self._request("POST", "/api/v1/stock/trades", body)

    def snapshot_ranks(self, group: str, rows: list[dict],
                       ts: str) -> dict:
        return self._request("POST", "/api/v1/stock/ranks/snapshot", {
            "group": group, "rows": rows, "ts": ts})

    def ranks(self, group: str, limit: int = 10) -> dict:
        return self._request("GET", "/api/v1/stock/ranks",
                             params={"group": group, "limit": limit})

    # ---------- companies ----------

    def register_company(self, group: str, owner: str, name: str,
                         capital_coins: int, idempotency_key: str,
                         ts: str) -> dict:
        return self._request("POST", "/api/v1/companies", {
            "group": group, "owner": owner, "name": name,
            "capital_coins": capital_coins,
            "idempotency_key": idempotency_key, "ts": ts})

    def companies(self, group: str, active_only: bool = False) -> dict:
        return self._request("GET", "/api/v1/companies", params={
            "group": group,
            "active_only": "true" if active_only else "false"})

    def company(self, group: str, code: str) -> dict:
        return self._request("GET", f"/api/v1/companies/{code}",
                             params={"group": group})

    def settle_company(self, group: str, code: str, period: str,
                       profit_cents: int, idempotency_key: str,
                       ts: str) -> dict:
        return self._request("POST", f"/api/v1/companies/{code}/settle", {
            "group": group, "period": period, "profit_cents": profit_cents,
            "idempotency_key": idempotency_key, "ts": ts})

    def delist_company(self, group: str, code: str, ts: str) -> dict:
        return self._request("POST", f"/api/v1/companies/{code}/delist", {
            "group": group, "ts": ts})

    def sync_company_prices(self, group: str, prices: list[dict],
                            ts: str) -> dict:
        return self._request("POST", "/api/v1/companies/prices", {
            "group": group, "prices": prices, "ts": ts})

    def health(self) -> dict:
        return self._request("GET", "/health")
