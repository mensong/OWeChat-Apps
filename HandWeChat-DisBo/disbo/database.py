# -*- coding: utf-8 -*-
"""共享数据服务客户端与异步钱包适配。

数据服务只允许经济类公共 API：查询、创建玩家、加减金币、原子奖励、
排行。所有写操作都带幂等键，重复处理同一条消息不会重复扣款。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request

logger = logging.getLogger("disbo.wallet")

# 超过该耗时的钱包调用打 WARNING，用于和网关超时、数据服务慢请求日志对账。
SLOW_CALL_SECONDS = 0.25


class DatabaseError(Exception):
    """数据服务调用失败。"""

    def __init__(self, message: str, status: int = 0) -> None:
        super().__init__(message)
        self.status = status


class InsufficientCoins(DatabaseError):
    """余额不足，数据服务以 400 拒绝扣款。"""


class PlayerNotFound(DatabaseError):
    """玩家不存在。"""


class DatabaseClient:
    """标准库实现的同步客户端，供 to_thread 调用。"""

    def __init__(self, base_url: str, token: str, timeout: float = 2.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout

    def _request(self, method: str, path: str, body: dict | None = None,
                 query: dict | None = None) -> dict:
        url = self.base_url + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        data = None
        headers = {"Accept": "application/json"}
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        request = urllib.request.Request(
            url, data=data, method=method, headers=headers
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise _http_error(exc) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise DatabaseError(str(exc)) from exc

    def ensure_player(self, group: str, name: str) -> dict:
        data = self._request(
            "POST", "/api/v1/players/ensure", {"group": group, "name": name}
        )
        return data["player"]

    def get_player(self, group: str, name: str) -> dict:
        data = self._request(
            "GET", "/api/v1/players", query={"group": group, "name": name}
        )
        return data["player"]

    def adjust_coins(self, group: str, name: str, delta: int, reason: str,
                     idempotency_key: str) -> int:
        data = self._request(
            "POST",
            "/api/v1/coins/adjust",
            {
                "group": group,
                "name": name,
                "delta": delta,
                "reason": reason,
                "idempotency_key": idempotency_key,
            },
        )
        return int(data["coins"])

    def reward(self, group: str, name: str, coins: int, reason: str,
               idempotency_key: str) -> int:
        data = self._request(
            "POST",
            "/api/v1/rewards",
            {
                "group": group,
                "name": name,
                "coins": coins,
                "reason": reason,
                "idempotency_key": idempotency_key,
            },
        )
        return int(data["coins"])


def _http_error(exc: urllib.error.HTTPError) -> DatabaseError:
    try:
        payload = json.loads(exc.read().decode("utf-8"))
    except Exception:
        payload = {}
    message = ""
    if isinstance(payload, dict):
        message = str(payload.get("error") or "")
    message = message or f"HTTP {exc.code}"
    if exc.code == 400 and "insufficient coins" in message:
        return InsufficientCoins(message, exc.code)
    if exc.code == 404:
        return PlayerNotFound(message, exc.code)
    return DatabaseError(message, exc.code)


class SharedWallet:
    """异步钱包：把同步 HTTP 调用放到线程里，避免阻塞事件循环。"""

    def __init__(self, client: DatabaseClient) -> None:
        self.client = client

    async def _call(self, func, *args):
        started = time.monotonic()
        try:
            return await asyncio.to_thread(func, *args)
        finally:
            elapsed = time.monotonic() - started
            if elapsed >= SLOW_CALL_SECONDS:
                logger.warning(
                    "钱包调用慢 %.0fms call=%s timeout=%ss",
                    elapsed * 1000.0,
                    getattr(func, "__name__", func),
                    self.client.timeout,
                )

    async def balance(self, group: str, player: str) -> int:
        try:
            data = await self._call(self.client.get_player, group, player)
            return int(data["coins"])
        except PlayerNotFound:
            data = await self._call(self.client.ensure_player, group, player)
            return int(data["coins"])

    async def debit(self, group: str, player: str, amount: int,
                    idempotency_key: str) -> int:
        # 已存在的玩家只发一次请求；扣款接口要求玩家已建，缺人时补建后重试。
        try:
            return await self._call(
                self.client.adjust_coins,
                group, player, -amount, "dice_bet", idempotency_key,
            )
        except PlayerNotFound:
            await self._call(self.client.ensure_player, group, player)
            return await self._call(
                self.client.adjust_coins,
                group, player, -amount, "dice_bet", idempotency_key,
            )

    async def credit(self, group: str, player: str, amount: int, reason: str,
                     idempotency_key: str) -> int:
        return await self._call(
            self.client.reward,
            group, player, amount, reason, idempotency_key,
        )


def short_key_part(value: str) -> str:
    """把昵称压成短哈希，保证幂等键不超过数据服务 128 字符上限。"""
    return hashlib.sha1(value.encode("utf-8")).hexdigest()[:12]
