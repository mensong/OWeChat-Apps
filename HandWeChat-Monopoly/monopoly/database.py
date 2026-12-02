# -*- coding: utf-8 -*-
"""共享数据服务客户端：对局结束时发放金币与魅力。"""

from __future__ import annotations

import json
import urllib.error
import urllib.request


class RewardError(Exception):
    pass


class DatabaseClient:
    def __init__(self, base_url: str, token: str, timeout: float = 3.0):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout

    def _post(self, path: str, body: dict) -> dict:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            self.base_url + path,
            data=data,
            method="POST",
            headers={
                "Content-Type": "application/json; charset=utf-8",
                "Authorization": f"Bearer {self.token}",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")
            raise RewardError(f"HTTP {exc.code}: {detail}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise RewardError(str(exc)) from exc

    def rewards(self, group: str, name: str, reason: str,
                idempotency_key: str, coins: int = 0,
                charm: float = 0.0) -> dict:
        return self._post("/api/v1/rewards", {
            "group": group,
            "name": name,
            "reason": reason,
            "idempotency_key": idempotency_key,
            "coins": coins,
            "charm": charm,
        })
