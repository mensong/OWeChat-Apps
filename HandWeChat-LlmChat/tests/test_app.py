# -*- coding: utf-8 -*-
import asyncio
import json
from types import SimpleNamespace

import httpx

from handwechat_llm.app import LLMApp, _Job
from handwechat_llm.config import config_from_dict
from handwechat_llm.llm import LLMClient
from handwechat_llm.memory import MemoryContext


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


class _CapturingLLM:
    def __init__(self, reply="新回复"):
        self.reply = reply
        self.messages = None

    async def complete(self, messages, **kwargs):
        self.messages = messages
        return self.reply

    async def close(self):
        return None


class _FailLLM:
    async def complete(self, messages, **kwargs):
        raise RuntimeError("boom")

    async def close(self):
        return None


class _FakeMemory:
    def __init__(self, context=None):
        self.context = context
        self.fetches = []
        self.closed = False

    async def fetch(self, chat, message_id=""):
        self.fetches.append((chat, message_id))
        return self.context

    async def close(self):
        self.closed = True


def _config(tmp_path, url, reply=None, memory=None, bot=None):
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
        "memory": {"enabled": False},
        "logging": {"dir": str(tmp_path / "logs")},
    }
    if reply is not None:
        data["reply"] = reply
    if memory is not None:
        data["memory"].update(memory)
    if bot is not None:
        data["bot"].update(bot)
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


def test_non_mention_is_passed_through(tmp_path):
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
        message_id="m1",
    )


def test_reply_has_ai_prefix(tmp_path):
    config = _config(tmp_path, "ws://127.0.0.1:9/never")
    client = _DummyClient(chat_type="group", title="测试群")
    app = LLMApp(config, llm=_FixedLLM("你好，我是测试回复"), client=client)
    asyncio.run(app._process_reply(_reply_job()))
    assert [text for text, _ in client.sent] == ["AI: 你好，我是测试回复"]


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


def test_context_and_summary_are_used(tmp_path):
    config = _config(
        tmp_path, "ws://127.0.0.1:9/never", memory={"enabled": True}
    )
    context = MemoryContext(
        summary="此前摘要",
        messages=[
            {"role": "user", "content": "张三：旧消息"},
            {"role": "assistant", "content": "旧回复"},
        ],
        ids={"m1"},
    )
    memory = _FakeMemory(context)
    llm = _CapturingLLM()
    app = LLMApp(
        config,
        llm=llm,
        client=_DummyClient(chat_type="group", title="测试群"),
        memory=memory,
    )
    asyncio.run(app._process_reply(_reply_job()))
    assert memory.fetches == [("测试群", "m1")]
    assert llm.messages[0]["role"] == "system"
    assert "此前摘要" in llm.messages[0]["content"]
    assert llm.messages[1:] == context.messages


def test_current_message_appended_when_missing(tmp_path):
    config = _config(
        tmp_path, "ws://127.0.0.1:9/never", memory={"enabled": True}
    )
    context = MemoryContext(
        messages=[{"role": "user", "content": "张三：旧消息"}],
        ids=set(),
    )
    llm = _CapturingLLM()
    app = LLMApp(
        config,
        llm=llm,
        client=_DummyClient(chat_type="group", title="测试群"),
        memory=_FakeMemory(context),
    )
    asyncio.run(app._process_reply(_reply_job()))
    assert llm.messages[-1] == {
        "role": "user",
        "content": "张三：@饭人休闲传 你好",
    }


def test_no_memory_sends_only_current_message(tmp_path):
    config = _config(tmp_path, "ws://127.0.0.1:9/never")
    llm = _CapturingLLM()
    app = LLMApp(
        config,
        llm=llm,
        client=_DummyClient(chat_type="group", title="测试群"),
    )
    asyncio.run(app._process_reply(_reply_job()))
    assert len(llm.messages) == 2
    assert llm.messages[1] == {
        "role": "user",
        "content": "张三：@饭人休闲传 你好",
    }


def test_model_decorations_are_stripped(tmp_path):
    config = _config(tmp_path, "ws://127.0.0.1:9/never")
    client = _DummyClient(chat_type="group", title="测试群")
    app = LLMApp(
        config,
        llm=_FixedLLM("AI: AI: [机器人:social-game] AI 毒鸡汤：随便说说"),
        client=client,
    )
    asyncio.run(app._process_reply(_reply_job()))
    assert [text for text, _ in client.sent] == ["AI: AI 毒鸡汤：随便说说"]


def test_decorations_only_reply_falls_back(tmp_path):
    config = _config(tmp_path, "ws://127.0.0.1:9/never")
    client = _DummyClient(chat_type="group", title="测试群")
    app = LLMApp(config, llm=_FixedLLM("AI: "), client=client)
    asyncio.run(app._process_reply(_reply_job()))
    assert [text for text, _ in client.sent] == [
        "抱歉，模型暂时不可用，请稍后再试。"
    ]


def test_history_prefix_is_stripped(tmp_path):
    config = _config(
        tmp_path, "ws://127.0.0.1:9/never", memory={"enabled": True}
    )
    context = MemoryContext(
        messages=[
            {"role": "user", "content": "张三：旧消息"},
            {"role": "assistant", "content": "AI: AI: 旧回复"},
            {
                "role": "assistant",
                "content": "[机器人:social-game] 转账成功",
            },
        ],
        ids={"m1"},
    )
    llm = _CapturingLLM()
    app = LLMApp(
        config,
        llm=llm,
        client=_DummyClient(chat_type="group", title="测试群"),
        memory=_FakeMemory(context),
    )
    asyncio.run(app._process_reply(_reply_job()))
    assert llm.messages[1:4] == [
        {"role": "user", "content": "张三：旧消息"},
        {"role": "assistant", "content": "旧回复"},
        {"role": "assistant", "content": "[机器人:social-game] 转账成功"},
    ]


def test_system_prompt_forbids_decorations(tmp_path):
    config = _config(tmp_path, "ws://127.0.0.1:9/never")
    llm = _CapturingLLM()
    app = LLMApp(
        config,
        llm=llm,
        client=_DummyClient(chat_type="group", title="测试群"),
    )
    asyncio.run(app._process_reply(_reply_job()))
    system = llm.messages[0]["content"]
    assert "格式要求" in system
    assert "[机器人:…]" in system


def _write_personas(tmp_path):
    personas_dir = tmp_path / "personas"
    personas_dir.mkdir(exist_ok=True)
    (personas_dir / "a.md").write_text(
        "---\nname: 测试助手\ndescription: 默认助手\ndefault: true\n---\n\n"
        "助手提示词\n",
        encoding="utf-8",
        newline="\n",
    )
    (personas_dir / "b.md").write_text(
        "---\nname: 可爱软妹子\ndescription: 软萌妹妹\n---\n\n软妹提示词\n",
        encoding="utf-8",
        newline="\n",
    )
    return personas_dir


def _command_job(prompt, sender="张三"):
    return _Job(
        kind="command",
        chat="测试群",
        sender=sender,
        content=f"@饭人休闲传 {prompt}",
        prompt=prompt,
        dispatch_id="d1",
        offer_id="o1",
        message_id="m1",
    )


def test_persona_list_command(tmp_path):
    _write_personas(tmp_path)
    config = _config(
        tmp_path,
        "ws://127.0.0.1:9/never",
        reply={"mention_sender": True},
        bot={"persona_dir": "personas"},
    )
    client = _DummyClient(chat_type="group", title="测试群")
    app = LLMApp(config, llm=_NoopLLM(), client=client)
    asyncio.run(app._process_command(_command_job("机器人列表")))
    assert len(client.sent) == 1
    text = client.sent[0][0]
    assert text.startswith("AI: 当前人格：测试助手")
    assert "1. 测试助手（当前）：默认助手" in text
    assert "2. 可爱软妹子：软萌妹妹" in text
    assert "[@张三]" not in text


def test_persona_switch_command_persists_and_changes_prompt(tmp_path):
    _write_personas(tmp_path)
    state = tmp_path / "persona_state.json"
    config = _config(
        tmp_path,
        "ws://127.0.0.1:9/never",
        bot={"persona_dir": "personas", "state_file": str(state)},
    )
    client = _DummyClient(chat_type="group", title="测试群")
    app = LLMApp(config, llm=_NoopLLM(), client=client)
    asyncio.run(
        app._process_command(_command_job("切换机器人-可爱软妹子"))
    )
    assert [text for text, _ in client.sent] == [
        "AI: 已切换人格为「可爱软妹子」：软萌妹妹"
    ]
    assert json.loads(state.read_text(encoding="utf-8")) == {
        "persona": "可爱软妹子"
    }

    llm = _CapturingLLM()
    reloaded = LLMApp(
        config,
        llm=llm,
        client=_DummyClient(chat_type="group", title="测试群"),
    )
    asyncio.run(reloaded._process_reply(_reply_job()))
    system = llm.messages[0]["content"]
    assert system.startswith("软妹提示词")
    assert "当前人格：可爱软妹子" in system


def test_persona_switch_unknown_and_missing_name(tmp_path):
    _write_personas(tmp_path)
    config = _config(
        tmp_path,
        "ws://127.0.0.1:9/never",
        bot={"persona_dir": "personas"},
    )
    client = _DummyClient(chat_type="group", title="测试群")
    app = LLMApp(config, llm=_NoopLLM(), client=client)
    asyncio.run(app._process_command(_command_job("切换机器人-不存在")))
    asyncio.run(app._process_command(_command_job("切换机器人")))
    unknown, usage = [text for text, _ in client.sent]
    assert unknown.startswith("AI: 没有找到人格「不存在」。")
    assert "2. 可爱软妹子：软萌妹妹" in unknown
    assert usage.startswith("AI: 用法：切换机器人-人格名。")
    assert app.personas.current.name == "测试助手"


def test_persona_command_end_to_end(tmp_path):
    _write_personas(tmp_path)
    config = _config(
        tmp_path,
        "ws://127.0.0.1:9/never",
        bot={"persona_dir": "personas"},
    )
    client = _DummyClient(chat_type="group", title="测试群")
    app = LLMApp(config, llm=_NoopLLM(), client=client)
    offer = SimpleNamespace(
        confidence=1.0,
        message_id="1",
        content="@饭人休闲传 切换机器人－可爱软妹子",
        sender="张三",
        dispatch_id="d1",
        offer_id="o1",
        message={"type": "text"},
    )

    async def run():
        decision = app._on_offer(offer)
        assert decision.action == "consume"
        await asyncio.sleep(0.2)
        await app.stop()

    asyncio.run(run())
    assert len(client.sent) == 1
    assert client.sent[0][0] == "AI: 已切换人格为「可爱软妹子」：软萌妹妹"


def test_bare_persona_command_without_mention(tmp_path):
    _write_personas(tmp_path)
    config = _config(
        tmp_path,
        "ws://127.0.0.1:9/never",
        bot={"persona_dir": "personas"},
    )
    client = _DummyClient(chat_type="group", title="测试群")
    app = LLMApp(config, llm=_NoopLLM(), client=client)
    offer = SimpleNamespace(
        confidence=1.0,
        message_id="1",
        content="切换机器人-可爱软妹子",
        sender="张三",
        dispatch_id="d1",
        offer_id="o1",
        message={"type": "text"},
    )

    async def run():
        decision = app._on_offer(offer)
        assert decision.action == "consume"
        await asyncio.sleep(0.2)
        await app.stop()

    asyncio.run(run())
    assert len(client.sent) == 1
    assert client.sent[0][0] == "AI: 已切换人格为「可爱软妹子」：软萌妹妹"


def test_bare_manager_list_command_without_mention(tmp_path):
    _write_personas(tmp_path)
    config = _config(
        tmp_path,
        "ws://127.0.0.1:9/never",
        bot={"persona_dir": "personas"},
    )
    client = _DummyClient(chat_type="group", title="测试群")
    app = LLMApp(config, llm=_NoopLLM(), client=client)
    offer = SimpleNamespace(
        confidence=1.0,
        message_id="1",
        content="机器人列表",
        sender="张三",
        dispatch_id="d1",
        offer_id="o1",
        message={"type": "text"},
    )

    async def run():
        decision = app._on_offer(offer)
        assert decision.action == "consume"
        await asyncio.sleep(0.2)
        await app.stop()

    asyncio.run(run())
    assert len(client.sent) == 1
    assert client.sent[0][0].startswith("AI: 当前人格：测试助手")


def test_non_command_without_mention_still_ignored(tmp_path):
    _write_personas(tmp_path)
    config = _config(
        tmp_path,
        "ws://127.0.0.1:9/never",
        bot={"persona_dir": "personas"},
    )
    client = _DummyClient(chat_type="group", title="测试群")
    app = LLMApp(config, llm=_NoopLLM(), client=client)
    offer = SimpleNamespace(
        confidence=1.0,
        message_id="1",
        content="今天天气不错",
        sender="张三",
        dispatch_id="d1",
        offer_id="o1",
        message={"type": "text"},
    )
    assert app._on_offer(offer).action == "rewrite"
