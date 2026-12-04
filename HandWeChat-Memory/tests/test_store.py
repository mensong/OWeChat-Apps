# -*- coding: utf-8 -*-
from handwechat_memory.store import MemoryStore


def _store(tmp_path) -> MemoryStore:
    return MemoryStore(tmp_path / "memory.db")


def _add(store, chat, content, *, role="user", **kwargs):
    return store.append(chat, role=role, content=content, **kwargs)


def test_append_and_dedupe_message_id(tmp_path):
    store = _store(tmp_path)
    first = _add(store, "测试群（2）", "你好", message_id="m1")
    assert first["duplicate"] is False
    second = _add(store, "测试群", "你好", message_id="m1")
    assert second["duplicate"] is True
    assert store.stats("测试群")["count"] == 1
    store.close()


def test_bot_reply_dedupe_uses_part_index(tmp_path):
    store = _store(tmp_path)
    for index in range(3):
        _add(
            store,
            "测试群",
            f"第{index}段",
            role="assistant",
            reply_id="r1",
            item_id="i1",
            part_index=index,
            app_id="checkin",
        )
    assert store.stats("测试群")["count"] == 3
    _add(
        store,
        "测试群",
        "第0段",
        role="assistant",
        reply_id="r1",
        item_id="i1",
        part_index=0,
        app_id="checkin",
    )
    assert store.stats("测试群")["count"] == 3
    store.close()


def test_context_respects_budgets_and_returns_ids(tmp_path):
    store = _store(tmp_path)
    for index in range(10):
        _add(
            store,
            "测试群",
            f"消息{index}" + "啊" * 20,
            message_id=f"m{index}",
        )
    payload = store.context("测试群", max_messages=3, max_chars=6000)
    assert [item["content"][:3] for item in payload["messages"]] == [
        "消息7",
        "消息8",
        "消息9",
    ]
    assert payload["ids"] == ["m7", "m8", "m9"]

    tiny = store.context("测试群", max_messages=10, max_chars=200)
    assert len(tiny["messages"]) == 7
    assert tiny["ids"] == [f"m{index}" for index in range(3, 10)]
    store.close()


def test_compression_segment_prefers_assistant_boundary(tmp_path):
    store = _store(tmp_path)
    for index in range(10):
        _add(store, "测试群", f"问{index}")
        _add(store, "测试群", f"答{index}", role="assistant")
    segment = store.compression_segment(
        "测试群", keep_recent=10, compress_batch=4
    )
    assert len(segment) == 4
    assert segment[-1]["role"] == "assistant"
    store.close()


def test_compression_segment_without_assistant(tmp_path):
    store = _store(tmp_path)
    for index in range(10):
        _add(store, "测试群", f"消息{index}")
    segment = store.compression_segment(
        "测试群", keep_recent=5, compress_batch=3
    )
    assert len(segment) == 3
    store.close()


def test_apply_summary_deletes_old_messages(tmp_path):
    store = _store(tmp_path)
    for index in range(5):
        _add(store, "测试群", f"消息{index}")
    segment = store.compression_segment(
        "测试群", keep_recent=2, compress_batch=3
    )
    removed = store.apply_summary(
        "测试群", segment[-1]["id"], "摘要内容"
    )
    assert removed == 3
    snapshot = store.snapshot("测试群")
    assert snapshot["summary"] == "摘要内容"
    assert len(snapshot["messages"]) == 2
    store.close()


def test_import_snapshot(tmp_path):
    store = _store(tmp_path)
    result = store.import_snapshot(
        "测试群",
        summary="旧摘要",
        messages=[
            {"role": "user", "content": "你好", "message_id": "m1"},
            {
                "role": "assistant",
                "content": "你好呀",
                "reply_id": "r1",
                "item_id": "i1",
            },
        ],
    )
    assert result["inserted"] == 2
    assert store.snapshot("测试群")["summary"] == "旧摘要"
    again = store.import_snapshot(
        "测试群",
        messages=[
            {"role": "user", "content": "你好", "message_id": "m1"},
        ],
    )
    assert again["inserted"] == 0
    store.close()
