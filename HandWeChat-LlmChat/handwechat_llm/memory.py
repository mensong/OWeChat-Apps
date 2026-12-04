# -*- coding: utf-8 -*-
"""读取 HandWeChat-Memory 的会话上下文；不可用时退化为无历史。"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import importlib
import importlib.util
import logging
import os
from pathlib import Path
import threading
import time

from .config import MemoryConfig


def _ensure_package() -> None:
    """让 LlmChat 在本地开发时能直接导入同级 HandWeChat-Memory。"""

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


@dataclass
class MemoryContext:
    summary: str = ""
    messages: list[dict] = field(default_factory=list)
    ids: set[str] = field(default_factory=set)


class MemoryContextClient:
    def __init__(
        self,
        config: MemoryConfig,
        app_id: str,
        logger: logging.Logger | None = None,
        client=None,
    ):
        self.config = config
        self.app_id = app_id
        self.logger = logger or logging.getLogger(__name__)
        self._client = client
        self._lock = threading.Lock()
        self._fail_until = 0.0

    async def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None

    async def fetch(
        self, chat: str, message_id: str = ""
    ) -> MemoryContext | None:
        config = self.config
        if not config.enabled:
            return None
        if time.monotonic() < self._fail_until:
            return None
        try:
            client = await asyncio.to_thread(self._ensure_client)
            data = await asyncio.wait_for(
                asyncio.to_thread(
                    client.context,
                    chat,
                    app_id=self.app_id,
                    max_messages=config.max_messages,
                    max_chars=config.max_chars,
                ),
                timeout=config.timeout_seconds + 0.2,
            )
        except asyncio.TimeoutError:
            self._mark_failed("超时")
            return None
        except Exception as exc:
            self._mark_failed(str(exc))
            return None

        messages = data.get("messages")
        ids = data.get("ids")
        return MemoryContext(
            summary=str(data.get("summary") or ""),
            messages=(
                [item for item in messages if isinstance(item, dict)]
                if isinstance(messages, list)
                else []
            ),
            ids=(
                {str(item) for item in ids if item}
                if isinstance(ids, list)
                else set()
            ),
        )

    def _ensure_client(self):
        if self._client is None:
            with self._lock:
                if self._client is None:
                    _ensure_package()
                    from handwechat_memory.client import (
                        HttpTransport,
                        MemoryClient,
                    )

                    transport = HttpTransport(
                        self.config.base_url,
                        timeout=self.config.timeout_seconds,
                    )
                    self._client = MemoryClient(
                        transport, self.config.token
                    )
        return self._client

    def _mark_failed(self, reason: str) -> None:
        self._fail_until = time.monotonic() + 30.0
        self.logger.warning("记忆服务不可用，暂停 30s：%s", reason)
