# -*- coding: utf-8 -*-
"""OpenAI 兼容的模型客户端。"""

from __future__ import annotations

import asyncio
import logging
import time

import httpx

from .config import LLMConfig


class LLMError(RuntimeError):
    """模型调用失败。"""


class _RequestError(Exception):
    def __init__(self, message: str, *, retryable: bool):
        super().__init__(message)
        self.retryable = retryable


class LLMClient:
    def __init__(
        self,
        config: LLMConfig,
        logger: logging.Logger | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.config = config
        self.logger = logger or logging.getLogger(__name__)
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(config.timeout_seconds),
            transport=transport,
        )

    async def complete(
        self,
        messages: list[dict],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> str:
        body = {
            "model": self.config.model,
            "messages": messages,
            "temperature": (
                self.config.temperature if temperature is None else temperature
            ),
            "max_tokens": (
                self.config.max_tokens if max_tokens is None else max_tokens
            ),
            "stream": False,
            "chat_template_kwargs": {
                "enable_thinking": self.config.enable_thinking
            },
        }
        headers = {"Content-Type": "application/json"}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"

        started = time.monotonic()
        last_error: Exception | None = None
        attempts = self.config.retries + 1

        for attempt in range(attempts):
            try:
                response = await self._client.post(
                    self.config.endpoint, headers=headers, json=body
                )
                if response.status_code == 429 or response.status_code >= 500:
                    raise _RequestError(
                        f"HTTP {response.status_code}: {response.text[:300]}",
                        retryable=True,
                    )
                if response.status_code >= 400:
                    raise _RequestError(
                        f"HTTP {response.status_code}: {response.text[:300]}",
                        retryable=False,
                    )
                try:
                    data = response.json()
                except ValueError as exc:
                    raise _RequestError(
                        f"响应不是 JSON：{response.text[:200]}", retryable=True
                    ) from exc

                content = self._extract(data)
                elapsed = time.monotonic() - started
                self.logger.info(
                    "模型响应 model=%s 耗时=%.2fs 长度=%d",
                    self.config.model,
                    elapsed,
                    len(content),
                )
                return content
            except (httpx.HTTPError, _RequestError) as exc:
                last_error = exc
                retryable = isinstance(exc, httpx.HTTPError) or getattr(
                    exc, "retryable", False
                )
                if attempt + 1 < attempts and retryable:
                    delay = self.config.retry_backoff_seconds * (attempt + 1)
                    self.logger.warning(
                        "模型请求失败（第 %d 次）：%s；%.1fs 后重试",
                        attempt + 1,
                        exc,
                        delay,
                    )
                    if delay > 0:
                        await asyncio.sleep(delay)
                    continue
                break

        raise LLMError(str(last_error) if last_error else "模型请求失败")

    async def close(self) -> None:
        await self._client.aclose()

    def _extract(self, data) -> str:
        if isinstance(data, dict) and data.get("error"):
            raise _RequestError(f"模型返回错误：{data['error']}", retryable=False)
        choices = data.get("choices") if isinstance(data, dict) else None
        if not isinstance(choices, list) or not choices:
            raise _RequestError("模型响应缺少 choices", retryable=True)
        first = choices[0]
        message = first.get("message") if isinstance(first, dict) else None
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, list):
            parts: list[str] = []
            for part in content:
                if isinstance(part, dict) and isinstance(part.get("text"), str):
                    parts.append(part["text"])
                elif isinstance(part, str):
                    parts.append(part)
            content = "".join(parts)
        if not isinstance(content, str):
            raise _RequestError("模型响应 content 不是字符串", retryable=True)
        usage = data.get("usage") if isinstance(data, dict) else None
        if isinstance(usage, dict):
            self.logger.debug("模型用量：%s", usage)
        return content
