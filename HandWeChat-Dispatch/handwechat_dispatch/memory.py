# -*- coding: utf-8 -*-
"""记忆服务适配：热路径读写失败一律降级，不阻塞归一。

Dispatch 是网关链路里的第一个应用，`on_offer` 受 deadline 约束；这里所有
网络调用都放在线程里并带短超时，连续失败后熔断一段时间。
"""

from __future__ import annotations

import asyncio
import importlib
import importlib.util
import logging
import os
from pathlib import Path
import time
from typing import Optional

from .config import MemorySettings


def _ensure_package() -> None:
    """让 Dispatch 在本地开发时能直接导入同级 HandWeChat-Memory。"""

    if importlib.util.find_spec("handwechat_memory") is not None:
        return
    here = Path(__file__).resolve()
    candidates = []
    env_home = os.environ.get("HANDWECHAT_MEMORY_HOME")
    if env_home:
        candidates.append(Path(env_home))
    candidates += [
        here.parents[2] / "HandWeChat-Memory",
        here.parents[1] / "HandWeChat-Memory",
    ]
    for path in candidates:
        if (path / "handwechat_memory" / "__init__.py").exists():
            import sys

            sys.path.insert(0, str(path))
            importlib.import_module("handwechat_memory")
            return
    raise ImportError(
        "找不到 handwechat_memory 包；请把 HANDWECHAT_MEMORY_HOME 指向 "
        "HandWeChat-Memory 目录")


class MemoryLink:
    def __init__(self, logger: Optional[logging.Logger] = None) -> None:
        self.logger = logger or logging.getLogger("handwechat_dispatch")
        self._settings: Optional[MemorySettings] = None
        self._client = None
        self._lock = asyncio.Lock()
        self._fail_until = 0.0

    async def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None
            self._settings = None

    async def record_user(
        self,
        settings: MemorySettings,
        *,
        chat: str,
        chat_type: Optional[str],
        sender: str,
        content: str,
        message_id: str,
        ts: str,
    ) -> None:
        if not settings.enabled or not settings.record:
            return
        if not chat or not (content or "").strip():
            return
        await self._call(
            settings,
            "append_message",
            chat,
            "user",
            content,
            title=chat,
            chat_type=chat_type,
            sender=sender,
            ts=ts,
            message_id=message_id,
            source="dispatch",
        )

    async def record_bot_reply(
        self, settings: MemorySettings, reply, chat: str
    ) -> None:
        if not settings.enabled or not settings.record:
            return
        if not chat:
            return
        text = str(getattr(reply, "text", "") or "").strip()
        images = getattr(reply, "images", ()) or ()
        if text and images:
            content = f"{text} [图片]"
        elif images:
            content = "[图片]"
        else:
            content = text
        if not content:
            return
        item_app = str(getattr(reply, "item_app", "") or "").strip()
        source_app = str(getattr(reply, "app_id", "") or "").strip()
        app_id = item_app or source_app or "unknown"
        ts = str(
            getattr(reply, "completed_at", "")
            or getattr(reply, "sent_at", "")
            or ""
        )
        await self._call(
            settings,
            "append_message",
            chat,
            "assistant",
            content,
            title=chat,
            chat_type=getattr(reply, "chat_type", None),
            ts=ts,
            reply_id=str(getattr(reply, "reply_id", "") or ""),
            item_id=str(getattr(reply, "item_id", "") or ""),
            part_index=int(getattr(reply, "part_index", 0) or 0),
            app_id=app_id,
            source="dispatch",
        )

    async def context_text(
        self, settings: MemorySettings, chat: str, app_id: str
    ) -> str:
        if not settings.enabled or not chat:
            return ""
        result = await self._call(
            settings,
            "context_text",
            chat,
            app_id=app_id,
            max_messages=settings.context_messages,
            max_chars=settings.context_chars,
        )
        return result or ""

    # ---------- 内部 ----------

    async def _client_for(self, settings: MemorySettings):
        async with self._lock:
            if self._client is not None and self._settings == settings:
                return self._client
            _ensure_package()
            from handwechat_memory.client import HttpTransport, MemoryClient

            if self._client is not None:
                self._client.close()
            transport = HttpTransport(
                settings.base_url, timeout=settings.timeout_seconds
            )
            self._client = MemoryClient(transport, settings.token)
            self._settings = settings
            return self._client

    async def _call(
        self, settings: MemorySettings, method: str, *args, **kwargs
    ):
        if time.monotonic() < self._fail_until:
            return None
        try:
            client = await self._client_for(settings)
            func = getattr(client, method)
            return await asyncio.wait_for(
                asyncio.to_thread(func, *args, **kwargs),
                timeout=settings.timeout_seconds + 0.2,
            )
        except asyncio.TimeoutError:
            self._mark_failed("超时")
        except Exception as exc:
            self._mark_failed(str(exc))
        return None

    def _mark_failed(self, reason: str) -> None:
        self._fail_until = time.monotonic() + 30.0
        self.logger.warning(
            "记忆服务不可用，暂停 30s：%s", reason
        )
