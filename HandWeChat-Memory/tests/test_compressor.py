# -*- coding: utf-8 -*-
from dataclasses import replace

import pytest

from handwechat_memory.compressor import Compressor
from handwechat_memory.config import CompressionSettings
from handwechat_memory.store import MemoryStore


class FakeSummarizer:
    def __init__(self, result="摘要", error=None):
        self.result = result
        self.error = error
        self.calls = 0
        self.messages = None

    def complete(self, messages, **kwargs):
        self.calls += 1
        self.messages = messages
        if self.error is not None:
            raise self.error
        return self.result


def _settings(**overrides):
    base = CompressionSettings(
        max_messages=4,
        keep_recent=3,
        compress_batch=2,
        max_context_chars=50000,
        hard_max_messages=10,
        summary_max_chars=100,
        quiet_seconds=0,
        tick_seconds=60,
        retry_seconds=300,
        max_rounds=3,
    )
    return replace(base, **overrides)


def _fill(store, count):
    for index in range(count):
        store.append(
            "测试群",
            role="user",
            content=f"消息{index}",
            sender="张三",
            message_id=f"m{index}",
        )


def test_tick_compresses_over_threshold(tmp_path):
    store = MemoryStore(tmp_path / "memory.db")
    summarizer = FakeSummarizer()
    compressor = Compressor(store, _settings(), summarizer)
    _fill(store, 6)
    assert compressor.tick() == 1
    snapshot = store.snapshot("测试群")
    assert snapshot["summary"] == "摘要"
    assert len(snapshot["messages"]) == 4
    store.close()


def test_quiet_period_blocks_compression(tmp_path):
    store = MemoryStore(tmp_path / "memory.db")
    compressor = Compressor(
        store, _settings(quiet_seconds=3600), FakeSummarizer()
    )
    _fill(store, 6)
    assert compressor.tick() == 0
    store.close()


def test_failure_keeps_messages_and_sets_retry(tmp_path):
    store = MemoryStore(tmp_path / "memory.db")
    compressor = Compressor(
        store, _settings(), FakeSummarizer(error=RuntimeError("boom"))
    )
    _fill(store, 6)
    assert compressor.tick() == 0
    stats = store.stats("测试群")
    assert stats["count"] == 6
    assert stats["next_retry_at"]
    store.close()


def test_hard_limit_drops_oldest_when_compression_fails(tmp_path):
    store = MemoryStore(tmp_path / "memory.db")
    compressor = Compressor(
        store,
        _settings(
            max_messages=4,
            keep_recent=3,
            compress_batch=2,
            hard_max_messages=5,
        ),
        FakeSummarizer(error=RuntimeError("boom")),
    )
    _fill(store, 12)
    compressor.tick()
    stats = store.stats("测试群")
    assert stats["count"] <= 5
    store.close()


def test_force_compress_one_batch(tmp_path):
    store = MemoryStore(tmp_path / "memory.db")
    compressor = Compressor(store, _settings(), FakeSummarizer())
    _fill(store, 4)
    assert compressor.compress_chat("测试群", force=True) is True
    snapshot = store.snapshot("测试群")
    assert snapshot["summary"] == "摘要"
    assert len(snapshot["messages"]) == 3
    # 只剩 keep_recent 条，没有可压缩的片段
    assert compressor.compress_chat("测试群", force=True) is False
    store.close()


def test_disabled_compression_does_nothing(tmp_path):
    store = MemoryStore(tmp_path / "memory.db")
    compressor = Compressor(
        store, _settings(enabled=False), FakeSummarizer()
    )
    _fill(store, 6)
    assert compressor.tick() == 0
    assert store.stats("测试群")["summary"] == ""
    store.close()


def test_summary_is_not_truncated(tmp_path):
    store = MemoryStore(tmp_path / "memory.db")
    long_summary = "摘要内容" * 100
    compressor = Compressor(
        store, _settings(summary_max_chars=100), FakeSummarizer(long_summary)
    )
    _fill(store, 6)
    assert compressor.tick() == 1
    assert store.snapshot("测试群")["summary"] == long_summary
    store.close()


def test_summary_prompt_includes_length_limit(tmp_path):
    store = MemoryStore(tmp_path / "memory.db")
    summarizer = FakeSummarizer()
    compressor = Compressor(
        store, _settings(summary_max_chars=100), summarizer
    )
    _fill(store, 6)
    compressor.tick()
    system_prompt = summarizer.messages[0]["content"]
    assert "摘要正文不超过 100 字" in system_prompt
    store.close()
