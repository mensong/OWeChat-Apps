# -*- coding: utf-8 -*-
import asyncio
import json
from types import SimpleNamespace

import httpx

from handwechat_llm.app import LLMApp, _Job
from handwechat_llm.config import config_from_dict
from handwechat_llm.llm import LLMClient


class _DummyClient:
    def __init__(self, chat_type="group", title="测试群"):
        self.context = SimpleNamespace(
            chat_title=title, chat_type=chat_type
        )
        self.sent = []

    async def stop(self):
        return None

    async def send(self, text, **kwargs):
        self.sent.append((text, kwargs))


class _NoopLLM:
    async def complete(self, messages, **kwargs):
        raise AssertionError("不应该调用模型")

    async def close(self):
        return None


class _FixedLLM:
    def __init__(self, reply):
        self.reply = reply

    async def complete(self, messages, **kwargs):
        return self.reply

    async def close(self):
        return None


class _FailLLM:
    async def complete(self, messages, **kwargs):
        raise RuntimeError("boom")

    async def close(self):
        return None


def _config(tmp_path, url, reply=None, memory=None):
    data = {
        "gateway": {
            "url": url,
            "app_id": "llm-chat",
            "token": "t",
            "reconnect_seconds": 0.5,
            "rules": [],
        },
        "bot": {"names": ["饭人休闲传"], "system_prompt": "测试人格"},
        "llm": {
            "base_url": "http://llm.local",
            "model": "m",
            "api_key": "k",
        },
        "memory": {
            "max_messages": 100,
            "keep_recent": 80,
            "compress_batch": 20,
            "dir": str(tmp_path / "memory"),
            "persist": True,
        },
        "logging": {"dir": str(tmp_path / "logs")},
    }
    if reply is not None:
        data["reply"] = reply
    if memory is not None:
        data["memory"].update(memory)
    return config_from_dict(data, tmp_path)


def _llm(config, reply="你好，我是测试回复"):
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["model"] == "m"
        return httpx.Response(
            200, json={"choices": [{"message": {"content": reply}}]}
        )

    return LLMClient(config.llm, transport=httpx.MockTransport(handler))


def test_end_to_end_group(tmp_path):
    asyncio.run(_run_reply(tmp_path, chat_type="group"))


def test_friend_chat_mention_responds(tmp_path):
    asyncio.run(_run_reply(tmp_path, chat_type="friend"))


async def _run_reply(tmp_path, chat_type):
    from websockets.asyncio.server import serve

    sent = []
    received = asyncio.Event()

    async def handler(ws):
        hello = json.loads(await ws.recv())
        assert hello["type"] == "hello"
        assert hello["protocol"] == 2
        assert hello["app_id"] == "llm-chat"
        assert hello["rules"] == []

        await ws.send(
            json.dumps(
                {
                    "type": "welcome",
                    "app_id": "llm-chat",
                    "protocol": 2,
                    "heartbeat_seconds": 20,
                    "pin": None,
                    "context": {
                        "online": True,
                        "listener_running": True,
                        "attached": True,
                        "chat_title": "测试群聊（2）",
                        "chat_type": chat_type,
                        "health_ok": True,
                        "upstream_connected": True,
                    },
                },
                ensure_ascii=False,
            )
        )
        await ws.send(
            json.dumps(
                {
                    "type": "offer",
                    "offer_id": "o1",
                    "dispatch_id": "d1",
                    "pinned": False,
                    "deadline_ms": 800,
                    "pin": None,
                    "message": {
                        "id": "1",
                        "cursor": 1,
                        "sender": "张三",
                        "content": "@饭人休闲传 你好",
                        "confidence": 1.0,
                        "received_at": "2026-11-25T20:00:00+08:00",
                    },
                    "response": [],
                },
                ensure_ascii=False,
            )
        )

        decision = json.loads(await asyncio.wait_for(ws.recv(), 5))
        assert decision["type"] == "decision"
        assert decision["offer_id"] == "o1"
        assert decision["action"] == "consume"

        frame = json.loads(await asyncio.wait_for(ws.recv(), 5))
        sent.append(frame)
        received.set()
        await asyncio.sleep(0.5)

    async with serve(handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        config = _config(
            tmp_path, f"ws://127.0.0.1:{port}/api/v1/gateway/ws/app"
        )
        app = LLMApp(config, llm=_llm(config))
        task = asyncio.create_task(app.run())
        try:
            await asyncio.wait_for(received.wait(), 5)
        finally:
            await app.stop()
            await asyncio.wait_for(task, 5)

    assert sent[0]["type"] == "send"
    assert sent[0]["text"] == "AI: 你好，我是测试回复"
    assert sent[0]["dispatch_id"] == "d1"

    memory = app.memory.get("测试群聊")
    assert [message.role for message in memory.messages] == [
        "user",
        "assistant",
    ]
    assert memory.messages[0].content == "@饭人休闲传 你好"
    assert memory.messages[0].sender == "张三"
    assert memory.messages[0].dispatch_id == "d1"
    assert memory.messages[1].content == "你好，我是测试回复"


def test_non_mention_is_recorded_without_reply(tmp_path):
    asyncio.run(_run_record_then_reply(tmp_path))


async def _run_record_then_reply(tmp_path):
    from websockets.asyncio.server import serve

    sent = []
    received = asyncio.Event()

    async def handler(ws):
        hello = json.loads(await ws.recv())
        assert hello["rules"] == []

        await ws.send(
            json.dumps(
                {
                    "type": "welcome",
                    "app_id": "llm-chat",
                    "protocol": 2,
                    "heartbeat_seconds": 20,
                    "pin": None,
                    "context": {
                        "chat_title": "测试群",
                        "chat_type": "group",
                    },
                },
                ensure_ascii=False,
            )
        )
        await ws.send(
            json.dumps(
                {
                    "type": "offer",
                    "offer_id": "o0",
                    "dispatch_id": "d0",
                    "pinned": False,
                    "deadline_ms": 800,
                    "pin": None,
                    "message": {
                        "id": "1",
                        "sender": "李四",
                        "content": "大家晚上好",
                        "confidence": 1.0,
                        "received_at": "2026-11-25T20:00:00+08:00",
                    },
                    "response": [],
                },
                ensure_ascii=False,
            )
        )
        decision = json.loads(await asyncio.wait_for(ws.recv(), 5))
        assert decision["action"] == "rewrite"

        await ws.send(
            json.dumps(
                {
                    "type": "offer",
                    "offer_id": "o1",
                    "dispatch_id": "d1",
                    "pinned": False,
                    "deadline_ms": 800,
                    "pin": None,
                    "message": {
                        "id": "2",
                        "sender": "张三",
                        "content": "@饭人休闲传 你好",
                        "confidence": 1.0,
                        "received_at": "2026-11-25T20:00:01+08:00",
                    },
                    "response": [],
                },
                ensure_ascii=False,
            )
        )
        decision = json.loads(await asyncio.wait_for(ws.recv(), 5))
        assert decision["action"] == "consume"

        frame = json.loads(await asyncio.wait_for(ws.recv(), 5))
        sent.append(frame)
        received.set()
        await asyncio.sleep(0.5)

    async with serve(handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        config = _config(
            tmp_path, f"ws://127.0.0.1:{port}/api/v1/gateway/ws/app"
        )
        app = LLMApp(config, llm=_llm(config))
        task = asyncio.create_task(app.run())
        try:
            await asyncio.wait_for(received.wait(), 5)
        finally:
            await app.stop()
            await asyncio.wait_for(task, 5)

    assert len(sent) == 1
    memory = app.memory.get("测试群")
    assert [message.role for message in memory.messages] == [
        "user",
        "user",
        "assistant",
    ]
    assert memory.messages[0].content == "大家晚上好"
    assert memory.messages[0].sender == "李四"
    assert memory.messages[1].content == "@饭人休闲传 你好"


def test_low_confidence_is_ignored(tmp_path):
    config = _config(tmp_path, "ws://127.0.0.1:9/never")
    app = LLMApp(
        config,
        llm=_NoopLLM(),
        client=_DummyClient(chat_type="group", title="测试群"),
    )
    offer = SimpleNamespace(
        confidence=0.7,
        message_id="1",
        content="@饭人休闲传 你好",
        sender="张三",
        dispatch_id="d1",
        offer_id="o1",
        message={},
    )
    assert app._on_offer(offer).action == "rewrite"


def test_empty_content_is_ignored(tmp_path):
    config = _config(tmp_path, "ws://127.0.0.1:9/never")
    app = LLMApp(
        config,
        llm=_NoopLLM(),
        client=_DummyClient(chat_type="group", title="测试群"),
    )
    offer = SimpleNamespace(
        confidence=1.0,
        message_id="1",
        content="   ",
        sender="张三",
        dispatch_id="d1",
        offer_id="o1",
        message={},
    )
    assert app._on_offer(offer).action == "rewrite"


def test_time_message_is_ignored(tmp_path):
    config = _config(tmp_path, "ws://127.0.0.1:9/never")
    app = LLMApp(
        config,
        llm=_NoopLLM(),
        client=_DummyClient(chat_type="group", title="测试群"),
    )
    offer = SimpleNamespace(
        confidence=1.0,
        message_id="1",
        content="20:28",
        sender="",
        dispatch_id="d1",
        offer_id="o1",
        message={"type": "time"},
    )
    assert app._on_offer(offer).action == "rewrite"


def _reply_job(sender="张三"):
    return _Job(
        kind="reply",
        chat="测试群",
        sender=sender,
        content="@饭人休闲传 你好",
        prompt="你好",
        dispatch_id="d1",
        offer_id="o1",
        received_at="2026-11-25T20:00:00+08:00",
    )


def test_reply_has_ai_prefix_and_memory_keeps_raw(tmp_path):
    config = _config(tmp_path, "ws://127.0.0.1:9/never")
    client = _DummyClient(chat_type="group", title="测试群")
    app = LLMApp(config, llm=_FixedLLM("你好，我是测试回复"), client=client)
    asyncio.run(app._process_reply(_reply_job()))
    assert [text for text, _ in client.sent] == ["AI: 你好，我是测试回复"]
    memory = app.memory.get("测试群")
    assert memory.messages[-1].content == "你好，我是测试回复"


def test_reply_prefix_can_be_disabled(tmp_path):
    config = _config(
        tmp_path, "ws://127.0.0.1:9/never", reply={"prefix": ""}
    )
    client = _DummyClient(chat_type="group", title="测试群")
    app = LLMApp(config, llm=_FixedLLM("你好"), client=client)
    asyncio.run(app._process_reply(_reply_job()))
    assert [text for text, _ in client.sent] == ["你好"]


def test_reply_prefix_on_every_chunk_within_limit(tmp_path):
    config = _config(
        tmp_path, "ws://127.0.0.1:9/never", reply={"max_chars": 50}
    )
    client = _DummyClient(chat_type="group", title="测试群")
    app = LLMApp(config, llm=_FixedLLM("啊" * 100), client=client)
    asyncio.run(app._process_reply(_reply_job()))
    texts = [text for text, _ in client.sent]
    assert len(texts) == 3
    assert all(text.startswith("AI: ") for text in texts)
    assert all(len(text) <= 50 for text in texts)
    assert "".join(text[len("AI: ") :] for text in texts) == "啊" * 100


def test_mention_sender_comes_before_prefix(tmp_path):
    config = _config(
        tmp_path, "ws://127.0.0.1:9/never", reply={"mention_sender": True}
    )
    client = _DummyClient(chat_type="group", title="测试群")
    app = LLMApp(config, llm=_FixedLLM("你好"), client=client)
    asyncio.run(app._process_reply(_reply_job()))
    assert client.sent[0][0] == "[@张三] AI: 你好"


def test_error_reply_has_no_prefix(tmp_path):
    config = _config(tmp_path, "ws://127.0.0.1:9/never")
    client = _DummyClient(chat_type="group", title="测试群")
    app = LLMApp(config, llm=_FailLLM(), client=client)
    asyncio.run(app._process_reply(_reply_job()))
    assert client.sent[0][0] == "抱歉，模型暂时不可用，请稍后再试。"


def _bot_reply(
    *,
    reply_id="b1",
    chat_title="测试群",
    text="签到成功",
    images=(),
    item_app="checkin",
    app_id="checkin",
    completed_at="2026-11-25T20:00:01+08:00",
):
    return SimpleNamespace(
        reply_id=reply_id,
        chat_title=chat_title,
        chat_type="group",
        text=text,
        images=images,
        item_id="r-1",
        item_app=item_app,
        sent_at="2026-11-25T20:00:00+08:00",
        completed_at=completed_at,
        task_id="send_1",
        status="success",
        part_index=0,
        part_count=1,
        app_id=app_id,
        dispatch_id="d1",
        offer_id="o1",
        request_id="",
    )


def _run_bot_replies(tmp_path, replies, *, memory=None):
    async def run():
        config = _config(
            tmp_path, "ws://127.0.0.1:9/never", memory=memory
        )
        app = LLMApp(
            config,
            llm=_NoopLLM(),
            client=_DummyClient(chat_type="group", title="测试群"),
        )
        for reply in replies:
            app._on_bot_reply(reply)
        await asyncio.sleep(0.05)
        await app.stop()
        return app

    return asyncio.run(run())


def test_bot_reply_from_other_app_is_recorded(tmp_path):
    app = _run_bot_replies(tmp_path, [_bot_reply()])
    memory = app.memory.get("测试群")
    assert [message.role for message in memory.messages] == ["assistant"]
    assert memory.messages[0].content == "签到成功"
    assert memory.messages[0].app_id == "checkin"
    assert memory.messages[0].reply_id == "b1"
    assert memory.render() == [
        {"role": "assistant", "content": "[机器人:checkin] 签到成功"}
    ]


def test_bot_reply_from_self_is_skipped(tmp_path):
    app = _run_bot_replies(
        tmp_path,
        [_bot_reply(item_app="llm-chat", app_id="llm-chat")],
    )
    assert app.memory.get("测试群").messages == []


def test_bot_reply_records_other_item_when_source_is_self(tmp_path):
    app = _run_bot_replies(
        tmp_path,
        [_bot_reply(item_app="checkin", app_id="llm-chat")],
    )
    memory = app.memory.get("测试群")
    assert len(memory.messages) == 1
    assert memory.messages[0].app_id == "checkin"


def test_bot_reply_dedupes_by_reply_id(tmp_path):
    app = _run_bot_replies(
        tmp_path,
        [_bot_reply(reply_id="same"), _bot_reply(reply_id="same")],
    )
    assert len(app.memory.get("测试群").messages) == 1


def test_bot_reply_image_only_and_chat_title_normalized(tmp_path):
    app = _run_bot_replies(
        tmp_path,
        [
            _bot_reply(
                chat_title="测试群聊（2）",
                text="",
                images=({"name": "a.gif", "size": 3},),
            )
        ],
    )
    memory = app.memory.get("测试群聊")
    assert len(memory.messages) == 1
    assert memory.messages[0].content == "[图片]"
    assert memory.render() == [
        {"role": "assistant", "content": "[机器人:checkin] [图片]"}
    ]


def test_bot_reply_can_be_disabled(tmp_path):
    app = _run_bot_replies(
        tmp_path,
        [_bot_reply()],
        memory={"record_bot_replies": False},
    )
    assert app.memory.get("测试群").messages == []


def test_bot_reply_frame_is_recorded(tmp_path):
    asyncio.run(_run_bot_reply_frame(tmp_path))


async def _run_bot_reply_frame(tmp_path):
    from websockets.asyncio.server import serve

    async def handler(ws):
        hello = json.loads(await ws.recv())
        assert hello["type"] == "hello"
        await ws.send(
            json.dumps(
                {
                    "type": "welcome",
                    "app_id": "llm-chat",
                    "protocol": 2,
                    "heartbeat_seconds": 20,
                    "pin": None,
                    "context": {
                        "chat_title": "测试群",
                        "chat_type": "group",
                    },
                },
                ensure_ascii=False,
            )
        )
        await ws.send(
            json.dumps(
                {
                    "type": "bot_reply",
                    "reply_id": "b1",
                    "chat": {"title": "测试群", "type": "group"},
                    "reply": {
                        "role": "bot",
                        "text": "签到成功",
                        "images": [],
                        "item_id": "r-1",
                        "item_app": "checkin",
                        "sent_at": "2026-11-25T20:00:00+08:00",
                        "completed_at": "2026-11-25T20:00:01+08:00",
                        "task_id": "send_1",
                        "status": "success",
                        "part_index": 0,
                        "part_count": 1,
                    },
                    "source": {
                        "app_id": "checkin",
                        "dispatch_id": "d1",
                        "offer_id": "o1",
                        "request_id": "",
                    },
                },
                ensure_ascii=False,
            )
        )
        await asyncio.sleep(0.5)

    async with serve(handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        config = _config(
            tmp_path, f"ws://127.0.0.1:{port}/api/v1/gateway/ws/app"
        )
        app = LLMApp(config, llm=_NoopLLM())
        task = asyncio.create_task(app.run())
        try:
            for _ in range(50):
                if app.memory.get("测试群").messages:
                    break
                await asyncio.sleep(0.02)
        finally:
            await app.stop()
            await asyncio.wait_for(task, 5)

    memory = app.memory.get("测试群")
    assert len(memory.messages) == 1
    assert memory.messages[0].role == "assistant"
    assert memory.messages[0].content == "签到成功"
    assert memory.messages[0].app_id == "checkin"
    assert memory.messages[0].reply_id == "b1"
