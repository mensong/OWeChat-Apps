# -*- coding: utf-8 -*-
import asyncio
import json

import httpx
import pytest

from handwechat_llm.config import LLMConfig
from handwechat_llm.llm import LLMClient, LLMError


def _config(**overrides):
    values = {
        "base_url": "http://llm.local",
        "model": "test-model",
        "api_key": "key",
        "retry_backoff_seconds": 0,
    }
    values.update(overrides)
    return LLMConfig(**values)


def _ok_response(text: str) -> httpx.Response:
    return httpx.Response(
        200, json={"choices": [{"message": {"content": text}}]}
    )


def test_complete_success():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/chat/completions"
        assert request.headers["Authorization"] == "Bearer key"
        body = json.loads(request.content)
        assert body["chat_template_kwargs"] == {"enable_thinking": False}
        return _ok_response("你好")

    async def run():
        client = LLMClient(_config(), transport=httpx.MockTransport(handler))
        try:
            return await client.complete([{"role": "user", "content": "hi"}])
        finally:
            await client.close()

    assert asyncio.run(run()) == "你好"


def test_retry_on_server_error():
    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        if calls["count"] == 1:
            return httpx.Response(500, text="boom")
        return _ok_response("重试成功")

    async def run():
        client = LLMClient(_config(), transport=httpx.MockTransport(handler))
        try:
            return await client.complete([{"role": "user", "content": "hi"}])
        finally:
            await client.close()

    assert asyncio.run(run()) == "重试成功"
    assert calls["count"] == 2


def test_no_retry_on_auth_error():
    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        return httpx.Response(401, text="unauthorized")

    async def run():
        client = LLMClient(_config(), transport=httpx.MockTransport(handler))
        try:
            await client.complete([{"role": "user", "content": "hi"}])
        finally:
            await client.close()

    with pytest.raises(LLMError):
        asyncio.run(run())
    assert calls["count"] == 1


def test_content_parts_joined():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": [{"text": "你"}, {"text": "好"}]}}
                ]
            },
        )

    async def run():
        client = LLMClient(_config(), transport=httpx.MockTransport(handler))
        try:
            return await client.complete([{"role": "user", "content": "hi"}])
        finally:
            await client.close()

    assert asyncio.run(run()) == "你好"
