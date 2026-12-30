# -*- coding: utf-8 -*-
"""标准库客户端：其他应用可直接引用，无需安装第三方依赖。

`MemoryClient` 里所有网络异常统一抛 :class:`UnavailableError`，调用方
按「记忆不可用」降级即可。
"""

from __future__ import annotations

import http.client
import json
import ssl
import threading
from urllib.parse import quote, urlencode, urlparse


class ClientError(Exception):
    def __init__(self, message: str, status: int = 0, code: str = ""):
        super().__init__(message)
        self.status = status
        self.code = code


class UnavailableError(ClientError):
    """连不上服务或请求超时。"""


class AuthError(ClientError):
    pass


class NotFoundError(LookupError, ClientError):
    pass


class BadRequestError(ValueError, ClientError):
    pass


class ServerError(ClientError):
    pass


class HttpTransport:
    def __init__(self, base_url: str, timeout: float = 1.0):
        parsed = urlparse(base_url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError(f"invalid memory url: {base_url}")
        self.scheme = parsed.scheme
        self.host = parsed.hostname
        self.port = parsed.port or (443 if parsed.scheme == "https" else 80)
        self.prefix = parsed.path.rstrip("/")
        self.timeout = float(timeout)
        self._local = threading.local()

    def _connection(self):
        conn = getattr(self._local, "conn", None)
        if conn is None:
            if self.scheme == "https":
                conn = http.client.HTTPSConnection(
                    self.host,
                    self.port,
                    timeout=self.timeout,
                    context=ssl.create_default_context(),
                )
            else:
                conn = http.client.HTTPConnection(
                    self.host, self.port, timeout=self.timeout
                )
            self._local.conn = conn
        return conn

    def _drop(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            try:
                conn.close()
            except OSError:
                pass
        self._local.conn = None

    def request(
        self, method: str, path: str, body: dict | None, token: str | None
    ) -> tuple[int, dict]:
        headers = {"Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        if token:
            headers["Authorization"] = f"Bearer {token}"
        last_error: Exception | None = None
        for attempt in (0, 1):
            conn = self._connection()
            try:
                conn.request(
                    method, self.prefix + path, body=data, headers=headers
                )
                response = conn.getresponse()
                raw = response.read()
                status = response.status
                break
            except (ConnectionError, OSError, http.client.HTTPException) as exc:
                last_error = exc
                self._drop()
                if attempt:
                    raise UnavailableError(
                        f"记忆服务不可达：{exc}"
                    ) from exc
        else:  # pragma: no cover - 循环必然 break 或抛错
            raise UnavailableError(str(last_error))
        payload = json.loads(raw.decode("utf-8")) if raw else {}
        return status, payload

    def close(self) -> None:
        self._drop()


class LocalTransport:
    """同进程调用服务，供测试与嵌入式场景使用。"""

    def __init__(self, service):
        self.service = service

    def request(
        self, method: str, path: str, body: dict | None, token: str | None
    ) -> tuple[int, dict]:
        return self.service.handle_request(method, path, body, token)

    def close(self) -> None:
        pass


class MemoryClient:
    def __init__(self, transport, token: str = ""):
        self.transport = transport
        self.token = token

    def close(self) -> None:
        self.transport.close()

    # ---------- 查询 ----------

    def health(self) -> dict:
        return self._request("GET", "/health")

    def context(
        self,
        chat: str,
        *,
        app_id: str | None = None,
        max_messages: int | None = None,
        max_chars: int | None = None,
    ) -> dict:
        query = urlencode(
            {
                key: value
                for key, value in {
                    "app_id": app_id,
                    "max_messages": max_messages,
                    "max_chars": max_chars,
                }.items()
                if value is not None
            }
        )
        suffix = f"?{query}" if query else ""
        return self._request(
            "GET", f"/api/v1/chats/{quote(chat, safe='')}/context{suffix}"
        )

    def context_text(
        self,
        chat: str,
        *,
        app_id: str | None = None,
        max_messages: int | None = None,
        max_chars: int | None = None,
    ) -> str:
        data = self.context(
            chat,
            app_id=app_id,
            max_messages=max_messages,
            max_chars=max_chars,
        )
        return "\n".join(
            str(item.get("content") or "")
            for item in data.get("messages", [])
        )

    def snapshot(self, chat: str) -> dict:
        return self._request(
            "GET", f"/api/v1/chats/{quote(chat, safe='')}"
        )

    # ---------- 写入 ----------

    def append_message(
        self,
        chat: str,
        role: str,
        content: str,
        *,
        title: str = "",
        chat_type: str | None = None,
        sender: str = "",
        ts: str = "",
        message_id: str = "",
        reply_id: str = "",
        item_id: str = "",
        part_index: int = 0,
        app_id: str = "",
        source: str = "",
    ) -> dict:
        body = {
            "chat": chat,
            "role": role,
            "content": content,
            "title": title,
            "chat_type": chat_type,
            "sender": sender,
            "ts": ts,
            "message_id": message_id,
            "reply_id": reply_id,
            "item_id": item_id,
            "part_index": part_index,
            "app_id": app_id,
            "source": source,
        }
        return self._request("POST", "/api/v1/messages", body)

    def import_snapshot(
        self,
        chat: str,
        *,
        summary: str = "",
        messages: list[dict] | None = None,
        title: str = "",
        chat_type: str | None = None,
    ) -> dict:
        return self._request(
            "POST",
            "/api/v1/import",
            {
                "chat": chat,
                "summary": summary,
                "messages": messages or [],
                "title": title,
                "chat_type": chat_type,
            },
        )

    def compress(self, chat: str) -> dict:
        return self._request(
            "POST", f"/api/v1/chats/{quote(chat, safe='')}/compress", {}
        )

    # ---------- 内部 ----------

    def _request(
        self, method: str, path: str, body: dict | None = None
    ) -> dict:
        status, data = self.transport.request(method, path, body, self.token)
        if status < 400:
            return data
        message = data.get("error") or f"HTTP {status}"
        code = data.get("code") or ""
        if status == 404:
            raise NotFoundError(message, status, code)
        if status == 400:
            raise BadRequestError(message, status, code)
        if status in (401, 403):
            raise AuthError(message, status, code)
        if status >= 500:
            raise ServerError(message, status, code)
        raise ClientError(message, status, code)
