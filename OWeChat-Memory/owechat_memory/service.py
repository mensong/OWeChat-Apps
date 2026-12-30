# -*- coding: utf-8 -*-
"""记忆服务：路由、鉴权与参数校验。"""

from __future__ import annotations

import hmac
from urllib.parse import parse_qs, unquote, urlsplit

from .compressor import Compressor
from .config import AppAccount
from .store import MemoryStore
from .text import normalize_chat_key, render_messages


class RequestError(Exception):
    def __init__(self, status: int, message: str, code: str = "bad_request"):
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code


class MemoryService:
    def __init__(
        self,
        store: MemoryStore,
        accounts: tuple[AppAccount, ...] = (),
        *,
        compressor: Compressor | None = None,
        compression_enabled: bool = False,
    ):
        self.store = store
        self.accounts = accounts
        self.compressor = compressor
        self.compression_enabled = compression_enabled

    def handle_request(
        self,
        method: str,
        path: str,
        body: dict | None,
        token: str | None,
    ) -> tuple[int, dict]:
        try:
            return self._route(method.upper(), path, body or {}, token)
        except RequestError as exc:
            return exc.status, {"error": exc.message, "code": exc.code}
        except ValueError as exc:
            return 400, {"error": str(exc), "code": "bad_request"}

    # ---------- 路由 ----------

    def _route(
        self, method: str, path: str, body: dict, token: str | None
    ) -> tuple[int, dict]:
        parsed = urlsplit(path)
        segments = [
            unquote(part)
            for part in parsed.path.strip("/").split("/")
            if part
        ]
        query = parse_qs(parsed.query)

        if method == "GET" and segments == ["health"]:
            return 200, self._health()

        if not segments or segments[0] != "api" or segments[1:2] != ["v1"]:
            raise RequestError(404, "not found", "not_found")
        rest = segments[2:]

        account = self._authenticate(token)
        if account is None:
            raise RequestError(401, "unauthorized", "unauthorized")

        if method == "GET" and len(rest) == 3 and rest[0] == "chats" and rest[2] == "context":
            self._require(account, "read")
            return 200, self._context(rest[1], query)
        if method == "GET" and len(rest) == 2 and rest[0] == "chats":
            self._require(account, "read")
            return 200, self._snapshot(rest[1])
        if method == "POST" and rest == ["messages"]:
            self._require(account, "write")
            return 200, self._append(body)
        if method == "POST" and len(rest) == 3 and rest[0] == "chats" and rest[2] == "compress":
            self._require(account, "admin")
            return 200, self._compress(rest[1])
        if method == "POST" and rest == ["import"]:
            self._require(account, "admin")
            return 200, self._import(body)
        raise RequestError(404, "not found", "not_found")

    # ---------- 鉴权 ----------

    def _authenticate(self, token: str | None) -> AppAccount | None:
        if not self.accounts:
            return AppAccount(
                id="anonymous",
                token="",
                scopes=frozenset({"read", "write", "admin"}),
            )
        if not token:
            return None
        for account in self.accounts:
            if hmac.compare_digest(account.token, token):
                return account
        return None

    @staticmethod
    def _require(account: AppAccount, scope: str) -> None:
        if not account.allows(scope):
            raise RequestError(403, "forbidden", "forbidden")

    # ---------- 处理器 ----------

    def _health(self) -> dict:
        counts = self.store.counts()
        return {
            "status": "ok",
            "chats": counts["chats"],
            "messages": counts["messages"],
            "compression": "on" if self.compression_enabled else "off",
        }

    def _context(self, chat: str, query: dict) -> dict:
        app_id = _query_string(query, "app_id", max_len=64)
        max_messages = _query_int(query, "max_messages", 50, 1, 500)
        max_chars = _query_int(query, "max_chars", 6000, 200, 50000)
        payload = self.store.context(
            chat,
            max_messages=max_messages,
            max_chars=max_chars,
            for_app_id=app_id,
        )
        payload["messages"] = render_messages(
            payload["messages"], app_id
        )
        payload["count"] = len(payload["messages"])
        return payload

    def _snapshot(self, chat: str) -> dict:
        payload = self.store.snapshot(chat)
        if payload is None:
            raise RequestError(404, "chat not found", "not_found")
        return payload

    def _append(self, body: dict) -> dict:
        chat = _body_string(body, "chat", required=True, max_len=200)
        role = _body_string(body, "role", required=True, max_len=16)
        if role not in ("user", "assistant"):
            raise RequestError(400, "role 必须是 user 或 assistant")
        content = _body_string(body, "content", required=True, max_len=10000)
        if not content.strip():
            raise RequestError(400, "content 不能为空")
        part_index = body.get("part_index", 0)
        if isinstance(part_index, bool) or not isinstance(part_index, int):
            raise RequestError(400, "part_index 必须是整数")
        return self.store.append(
            chat,
            role=role,
            content=content,
            title=_body_string(body, "title", max_len=200),
            chat_type=_body_string(body, "chat_type", max_len=32) or None,
            sender=_body_string(body, "sender", max_len=200),
            ts=_body_string(body, "ts", max_len=64),
            message_id=_body_string(body, "message_id", max_len=200),
            reply_id=_body_string(body, "reply_id", max_len=200),
            item_id=_body_string(body, "item_id", max_len=200),
            part_index=part_index,
            app_id=_body_string(body, "app_id", max_len=64),
            source=_body_string(body, "source", max_len=64),
        )

    def _compress(self, chat: str) -> dict:
        if self.compressor is None or not self.compression_enabled:
            raise RequestError(
                503, "compression disabled", "compression_disabled"
            )
        key = normalize_chat_key(chat)
        if not key:
            raise RequestError(400, "chat 不能为空")
        if self.store.snapshot(key) is None:
            raise RequestError(404, "chat not found", "not_found")
        compressed = self.compressor.compress_chat(key, force=True)
        snapshot = self.store.snapshot(key) or {}
        return {
            "ok": True,
            "chat": key,
            "compressed": compressed,
            "summary": snapshot.get("summary", ""),
            "messages": len(snapshot.get("messages", [])),
        }

    def _import(self, body: dict) -> dict:
        chat = _body_string(body, "chat", required=True, max_len=200)
        messages = body.get("messages", [])
        if not isinstance(messages, list):
            raise RequestError(400, "messages 必须是数组")
        if len(messages) > 5000:
            raise RequestError(400, "messages 最多 5000 条")
        clean: list[dict] = []
        for index, item in enumerate(messages):
            if not isinstance(item, dict):
                raise RequestError(400, f"messages[{index}] 必须是对象")
            role = item.get("role")
            if role not in ("user", "assistant"):
                raise RequestError(400, f"messages[{index}].role 不合法")
            clean.append(item)
        return self.store.import_snapshot(
            chat,
            messages=clean,
            summary=_body_string(body, "summary", max_len=8000),
            title=_body_string(body, "title", max_len=200),
            chat_type=_body_string(body, "chat_type", max_len=32) or None,
        )


def _body_string(
    body: dict,
    key: str,
    *,
    required: bool = False,
    max_len: int = 200,
) -> str:
    value = body.get(key, "")
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise RequestError(400, f"{key} 必须是字符串")
    value = value.strip()
    if required and not value:
        raise RequestError(400, f"{key} 不能为空")
    if len(value) > max_len:
        raise RequestError(400, f"{key} 最长 {max_len} 个字符")
    return value


def _query_string(query: dict, key: str, *, max_len: int = 200) -> str:
    values = query.get(key)
    if not values:
        return ""
    value = (values[0] or "").strip()
    if len(value) > max_len:
        raise RequestError(400, f"{key} 最长 {max_len} 个字符")
    return value


def _query_int(
    query: dict, key: str, default: int, minimum: int, maximum: int
) -> int:
    values = query.get(key)
    if not values or not values[0].strip():
        return default
    try:
        value = int(values[0])
    except ValueError as exc:
        raise RequestError(400, f"{key} 必须是整数") from exc
    if value < minimum or value > maximum:
        raise RequestError(
            400, f"{key} 必须在 {minimum} 到 {maximum} 之间"
        )
    return value
