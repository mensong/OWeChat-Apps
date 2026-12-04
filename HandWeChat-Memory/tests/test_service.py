# -*- coding: utf-8 -*-
import pytest

from handwechat_memory.client import (
    AuthError,
    LocalTransport,
    MemoryClient,
    NotFoundError,
    ServerError,
)
from handwechat_memory.config import AppAccount
from handwechat_memory.service import MemoryService
from handwechat_memory.store import MemoryStore


def _service(tmp_path, *, accounts=True):
    store = MemoryStore(tmp_path / "memory.db")
    apps = (
        (
            AppAccount("dispatch", "w-token", frozenset({"read", "write"})),
            AppAccount("llm-chat", "r-token", frozenset({"read"})),
        )
        if accounts
        else ()
    )
    service = MemoryService(store, apps)
    return store, service


def _client(service, token=""):
    return MemoryClient(LocalTransport(service), token)


def test_health_needs_no_token(tmp_path):
    store, service = _service(tmp_path)
    payload = _client(service).health()
    assert payload["status"] == "ok"
    assert payload["compression"] == "off"
    store.close()


def test_auth_and_scopes(tmp_path):
    store, service = _service(tmp_path)
    with pytest.raises(AuthError):
        _client(service).context("测试群")
    with pytest.raises(AuthError):
        _client(service, "bad").context("测试群")
    with pytest.raises(AuthError):
        _client(service, "r-token").append_message(
            "测试群", "user", "你好", message_id="m1"
        )
    _client(service, "w-token").append_message(
        "测试群", "user", "你好", message_id="m1"
    )
    store.close()


def test_append_and_context_rendering(tmp_path):
    store, service = _service(tmp_path)
    writer = _client(service, "w-token")
    reader = _client(service, "r-token")
    writer.append_message(
        "测试群聊（2）",
        "user",
        "签到",
        sender="张三",
        message_id="m1",
        title="测试群聊",
    )
    writer.append_message(
        "测试群聊",
        "assistant",
        "签到成功",
        app_id="checkin",
        reply_id="r1",
        item_id="i1",
    )
    writer.append_message(
        "测试群聊",
        "assistant",
        "我在",
        app_id="llm-chat",
        reply_id="r2",
        item_id="i2",
    )
    payload = reader.context("测试群聊", app_id="llm-chat")
    assert payload["chat"] == "测试群聊"
    assert payload["messages"] == [
        {"role": "user", "content": "张三：签到"},
        {"role": "assistant", "content": "[机器人:checkin] 签到成功"},
        {"role": "assistant", "content": "我在"},
    ]
    assert payload["ids"] == [
        "m1",
        "reply:r1:i1:0",
        "reply:r2:i2:0",
    ]
    text = reader.context_text("测试群聊", app_id="llm-chat")
    assert "张三：签到" in text
    store.close()


def test_unknown_chat_context_is_empty(tmp_path):
    store, service = _service(tmp_path)
    payload = _client(service, "r-token").context("不存在的群")
    assert payload["summary"] == ""
    assert payload["messages"] == []
    store.close()


def test_snapshot_404(tmp_path):
    store, service = _service(tmp_path)
    with pytest.raises(NotFoundError):
        _client(service, "r-token").snapshot("不存在")
    store.close()


def test_import_requires_admin(tmp_path):
    store, service = _service(tmp_path)
    service.accounts = (
        AppAccount("admin", "a-token", frozenset({"admin"})),
    )
    client = MemoryClient(LocalTransport(service), "a-token")
    client.import_snapshot(
        "测试群", summary="摘要", messages=[{"role": "user", "content": "你好"}]
    )
    assert store.snapshot("测试群")["summary"] == "摘要"
    store.close()


def test_compression_endpoint_disabled(tmp_path):
    store, service = _service(tmp_path)
    service.accounts = (
        AppAccount("admin", "a-token", frozenset({"admin"})),
    )
    client = MemoryClient(LocalTransport(service), "a-token")
    with pytest.raises(ServerError):
        client.compress("测试群")
    store.close()


class _FakeSummarizer:
    def complete(self, messages, **kwargs):
        return "摘要"


def test_compress_endpoint(tmp_path):
    from handwechat_memory.compressor import Compressor
    from handwechat_memory.config import CompressionSettings

    store = MemoryStore(tmp_path / "memory.db")
    settings = CompressionSettings(
        max_messages=4,
        keep_recent=2,
        compress_batch=2,
        max_context_chars=50000,
        hard_max_messages=10,
        summary_max_chars=100,
        quiet_seconds=0,
    )
    compressor = Compressor(store, settings, _FakeSummarizer())
    service = MemoryService(
        store,
        (AppAccount("admin", "a-token", frozenset({"admin"})),),
        compressor=compressor,
        compression_enabled=True,
    )
    for index in range(5):
        store.append(
            "测试群",
            role="user",
            content=f"消息{index}",
            message_id=f"m{index}",
        )
    result = MemoryClient(LocalTransport(service), "a-token").compress(
        "测试群"
    )
    assert result["compressed"] is True
    assert result["summary"] == "摘要"
    assert result["messages"] == 3
    store.close()
