# -*- coding: utf-8 -*-
from handwechat_llm.config import MemoryConfig
from handwechat_llm.memory import ChatMemory, MemoryStore, Message


def _fill(memory: ChatMemory, turns: int) -> None:
    for index in range(turns):
        memory.add_user(f"问题{index}", "张三", ts="2026-11-25T10:00:00+08:00")
        memory.add_assistant(f"回答{index}", ts="2026-11-25T10:00:01+08:00")


def test_needs_compression_threshold():
    memory = ChatMemory(chat="测试群")
    _fill(memory, 15)
    assert len(memory.messages) == 30
    assert memory.needs_compression(30) is False
    memory.add_user("再来一条", "张三")
    assert memory.needs_compression(30) is True


def test_compression_segment_keeps_pairs():
    memory = ChatMemory(chat="测试群")
    _fill(memory, 15)
    memory.add_user("再来一条", "张三")
    segment = memory.compression_segment(keep_recent=20, compress_batch=10)
    assert segment is not None
    assert len(segment) == 10
    assert segment[-1].role == "assistant"


def test_compression_segment_avoids_dangling_user():
    memory = ChatMemory(chat="测试群")
    _fill(memory, 10)
    memory.add_user("只有提问没有回答", "张三")
    memory.add_user("又一条", "张三")
    segment = memory.compression_segment(keep_recent=4, compress_batch=10)
    assert segment is not None
    assert segment[-1].role == "assistant"


def test_compression_segment_without_assistant():
    memory = ChatMemory(chat="测试群")
    for index in range(30):
        memory.add_user(f"消息{index}", "张三")
    segment = memory.compression_segment(keep_recent=20, compress_batch=10)
    assert segment is not None
    assert len(segment) == 10


def test_compression_segment_searches_forward_for_assistant():
    memory = ChatMemory(chat="测试群")
    for index in range(10):
        memory.add_user(f"早{index}", "张三")
    memory.add_assistant("早上的回复")
    for index in range(10):
        memory.add_user(f"晚{index}", "李四")
    segment = memory.compression_segment(keep_recent=4, compress_batch=10)
    assert segment is not None
    assert len(segment) == 11
    assert segment[-1].role == "assistant"


def test_apply_summary_and_drop():
    memory = ChatMemory(chat="测试群")
    _fill(memory, 15)
    memory.add_user("再来一条", "张三")
    segment = memory.compression_segment(keep_recent=20, compress_batch=10)
    memory.apply_summary(len(segment), "摘要内容")
    assert memory.summary == "摘要内容"
    assert len(memory.messages) == 21
    memory.drop_oldest(1)
    assert len(memory.messages) == 20


def test_render_labels_sender():
    memory = ChatMemory(chat="测试群")
    memory.add_user("你好", "张三")
    memory.add_assistant("你好呀")
    assert memory.render() == [
        {"role": "user", "content": "张三：你好"},
        {"role": "assistant", "content": "你好呀"},
    ]


def test_render_merges_consecutive_users():
    memory = ChatMemory(chat="测试群")
    memory.add_user("晚上好", "张三")
    memory.add_user("吃了吗", "李四")
    memory.add_assistant("还没")
    memory.add_user("我也是", "王五")
    assert memory.render() == [
        {"role": "user", "content": "张三：晚上好\n李四：吃了吗"},
        {"role": "assistant", "content": "还没"},
        {"role": "user", "content": "王五：我也是"},
    ]


def test_render_labels_other_bot_app():
    memory = ChatMemory(chat="测试群")
    memory.add_user("你好", "张三", dispatch_id="d1")
    memory.add_bot_reply(
        "签到成功",
        "checkin",
        ts="2026-11-25T20:00:01+08:00",
        reply_id="r1",
    )
    memory.add_assistant("我是自己的回复")
    assert memory.render() == [
        {"role": "user", "content": "张三：你好"},
        {"role": "assistant", "content": "[机器人:checkin] 签到成功"},
        {"role": "assistant", "content": "我是自己的回复"},
    ]


def test_find_reply_and_serialization():
    memory = ChatMemory(chat="测试群")
    memory.add_bot_reply(
        "签到成功",
        "checkin",
        ts="2026-11-25T20:00:01+08:00",
        reply_id="r1",
    )
    found = memory.find_reply("r1")
    assert found is not None
    assert found.app_id == "checkin"
    assert found.reply_id == "r1"
    assert memory.find_reply("missing") is None

    restored = ChatMemory.from_dict(memory.to_dict(), "测试群")
    assert restored.messages[0].app_id == "checkin"
    assert restored.messages[0].reply_id == "r1"


def test_message_from_dict_defaults_bot_fields():
    message = Message.from_dict({"role": "assistant", "content": "旧回复"})
    assert message is not None
    assert message.app_id == ""
    assert message.reply_id == ""
    assert message.render() == "旧回复"


def test_find_dispatch():
    memory = ChatMemory(chat="测试群")
    memory.add_user("一", "张三", dispatch_id="d1")
    memory.add_assistant("回一")
    memory.add_user("二", "李四", dispatch_id="d2")
    assert memory.find_dispatch("d1") is not None
    assert memory.find_dispatch("d1").content == "一"
    assert memory.find_dispatch("missing") is None


def test_persistence_roundtrip(tmp_path):
    config = MemoryConfig(
        max_messages=30,
        keep_recent=20,
        compress_batch=10,
        summary_max_chars=800,
        persist=True,
        dir=tmp_path,
    )
    store = MemoryStore(config)
    memory = store.get("测试群")
    memory.add_user("你好", "张三", dispatch_id="d1")
    memory.add_assistant("你好呀")
    memory.summary = "摘要"
    store.save(memory)

    reloaded = MemoryStore(config).get("测试群")
    assert reloaded.summary == "摘要"
    assert len(reloaded.messages) == 2
    assert reloaded.messages[0].sender == "张三"
    assert reloaded.messages[0].dispatch_id == "d1"


def test_persist_disabled_writes_nothing(tmp_path):
    config = MemoryConfig(persist=False, dir=tmp_path)
    store = MemoryStore(config)
    memory = store.get("测试群")
    memory.add_user("你好", "张三")
    store.save(memory)
    assert list(tmp_path.iterdir()) == []


def test_corrupt_file_starts_empty(tmp_path):
    config = MemoryConfig(persist=True, dir=tmp_path)
    store = MemoryStore(config)
    path = store._path("测试群")
    path.write_text("{bad json", encoding="utf-8")
    memory = store.get("测试群")
    assert memory.messages == []
    assert memory.summary == ""


def test_migrate_legacy_chat_title(tmp_path):
    config = MemoryConfig(persist=True, dir=tmp_path)
    store = MemoryStore(config)
    legacy = store.get("测试群聊（2）")
    legacy.add_user("你好", "张三", dispatch_id="d1")
    legacy.add_assistant("你好呀")
    assert store.save(legacy)
    legacy_path = store._path("测试群聊（2）")
    assert legacy_path.exists()

    migrated_store = MemoryStore(config)
    migrated_store.migrate_titles()

    memory = migrated_store.get("测试群聊")
    assert [message.content for message in memory.messages] == ["你好", "你好呀"]
    assert not legacy_path.exists()
    assert (tmp_path / f"{legacy_path.name}.migrated").exists()


def test_message_from_dict_tolerates_invalid():
    assert Message.from_dict({"role": "system", "content": "x"}) is None
    assert Message.from_dict({"role": "user", "content": 1}) is None
    message = Message.from_dict(
        {"role": "user", "content": "hi", "sender": "张三"}
    )
    assert message is not None
    assert message.render() == "张三：hi"
