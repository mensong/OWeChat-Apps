# -*- coding: utf-8 -*-
import asyncio
import logging

from handwechat_llm.config import MemoryConfig
from handwechat_llm.memory import MemoryContextClient, _ensure_package

_ensure_package()

from handwechat_memory.client import LocalTransport, MemoryClient  # noqa: E402
from handwechat_memory.service import MemoryService  # noqa: E402
from handwechat_memory.store import MemoryStore  # noqa: E402


def _memory_config(**overrides):
    base = dict(
        enabled=True,
        base_url="http://127.0.0.1:8102",
        max_messages=10,
        max_chars=6000,
    )
    base.update(overrides)
    return MemoryConfig(**base)


def _setup(tmp_path):
    store = MemoryStore(tmp_path / "memory.db")
    service = MemoryService(store, ())
    return store, MemoryClient(LocalTransport(service), "")


def test_fetch_returns_summary_and_messages(tmp_path):
    store, client = _setup(tmp_path)
    store.append(
        "测试群（2）",
        role="user",
        content="你好",
        sender="张三",
        message_id="m1",
    )
    store.append(
        "测试群",
        role="assistant",
        content="在",
        app_id="llm-chat",
        reply_id="r1",
        item_id="i1",
    )
    store.apply_summary("测试群", 0, "此前聊过天气")
    adapter = MemoryContextClient(
        _memory_config(), "llm-chat", logging.getLogger("test"), client=client
    )
    context = asyncio.run(adapter.fetch("测试群", "m1"))
    assert context is not None
    assert context.summary == "此前聊过天气"
    assert context.messages == [
        {"role": "user", "content": "张三：你好"},
        {"role": "assistant", "content": "在"},
    ]
    assert "m1" in context.ids
    asyncio.run(adapter.close())
    store.close()


def test_disabled_returns_none(tmp_path):
    adapter = MemoryContextClient(MemoryConfig(enabled=False), "llm-chat")
    assert asyncio.run(adapter.fetch("测试群")) is None


class _FailingClient:
    def __init__(self):
        self.calls = 0

    def context(self, *args, **kwargs):
        self.calls += 1
        raise RuntimeError("down")

    def close(self):
        pass


def test_failure_degrades_and_circuits(tmp_path):
    failing = _FailingClient()
    adapter = MemoryContextClient(
        _memory_config(), "llm-chat", client=failing
    )
    assert asyncio.run(adapter.fetch("测试群")) is None
    assert asyncio.run(adapter.fetch("测试群")) is None
    assert failing.calls == 1
