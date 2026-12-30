# -*- coding: utf-8 -*-
"""OpenAI 兼容的摘要模型客户端（同步，供压缩线程使用）。"""

from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request

from .config import LLMSettings


class LLMError(RuntimeError):
    """模型调用失败。"""

    def __init__(self, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


class Summarizer:
    def __init__(
        self,
        settings: LLMSettings,
        logger: logging.Logger | None = None,
    ):
        self.settings = settings
        self.logger = logger or logging.getLogger(__name__)

    def complete(
        self,
        messages: list[dict],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> str:
        settings = self.settings
        if not settings.base_url or not settings.model:
            raise LLMError("未配置 llm.base_url / llm.model")
        body = {
            "model": settings.model,
            "messages": messages,
            "temperature": (
                settings.temperature if temperature is None else temperature
            ),
            "max_tokens": (
                settings.max_tokens if max_tokens is None else max_tokens
            ),
            "stream": False,
            "chat_template_kwargs": {
                "enable_thinking": settings.enable_thinking
            },
        }
        payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json; charset=utf-8"}
        if settings.api_key:
            headers["Authorization"] = f"Bearer {settings.api_key}"

        started = time.monotonic()
        attempts = settings.retries + 1
        last_error: LLMError | None = None
        for attempt in range(attempts):
            try:
                raw = self._post(headers, payload)
                content = self._extract(raw)
                elapsed = time.monotonic() - started
                self.logger.info(
                    "摘要模型响应 model=%s 耗时=%.2fs 长度=%d",
                    settings.model,
                    elapsed,
                    len(content),
                )
                return content
            except LLMError as exc:
                last_error = exc
                if attempt + 1 < attempts and exc.retryable:
                    delay = settings.retry_backoff_seconds * (attempt + 1)
                    self.logger.warning(
                        "摘要请求失败（第 %d 次）：%s；%.1fs 后重试",
                        attempt + 1,
                        exc,
                        delay,
                    )
                    if delay > 0:
                        time.sleep(delay)
                    continue
                break
        raise last_error or LLMError("模型请求失败")

    def _post(self, headers: dict, payload: bytes) -> bytes:
        request = urllib.request.Request(
            self.settings.endpoint,
            data=payload,
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(
                request, timeout=self.settings.timeout_seconds
            ) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", "replace")[:300]
            except OSError:
                pass
            raise LLMError(
                f"HTTP {exc.code}: {detail}",
                retryable=exc.code == 429 or exc.code >= 500,
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise LLMError(f"模型请求失败：{exc}", retryable=True) from exc

    @staticmethod
    def _extract(raw: bytes) -> str:
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise LLMError(
                f"响应不是 JSON：{raw[:200]!r}", retryable=True
            ) from exc
        if isinstance(data, dict) and data.get("error"):
            raise LLMError(f"模型返回错误：{data['error']}")
        choices = data.get("choices") if isinstance(data, dict) else None
        if not isinstance(choices, list) or not choices:
            raise LLMError("模型响应缺少 choices", retryable=True)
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
            raise LLMError("模型响应 content 不是字符串", retryable=True)
        usage = data.get("usage") if isinstance(data, dict) else None
        if isinstance(usage, dict):
            logging.getLogger(__name__).debug("摘要模型用量：%s", usage)
        return content
