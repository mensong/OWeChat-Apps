# -*- coding: utf-8 -*-
"""DispatchApp 归一与 LLM 触发条件测试。"""

from __future__ import annotations

import json
import logging
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from handwechat_gateway_sdk import Offer

from handwechat_dispatch.app import DispatchApp
from handwechat_dispatch.config import ConfigStore
from handwechat_dispatch.llm import LLMError, LLMRewrite


def config_dict() -> dict:
    return {
        "gateway": {
            "url": "ws://127.0.0.1:8100/api/v1/gateway/ws/app",
            "app_id": "dispatch",
            "token": "dispatch-token",
        },
        "bot_names": ["小助手", "饭人休闲传"],
        "canonical_mention": "@bot",
        "commands": {
            "签到": {"aliases": ["signin"]},
            "看图": {"aliases": [], "require_bot_mention": True},
            "我的提醒": {"aliases": [], "require_bot_mention": True},
        },
        "llm": {
            "enabled": True,
            "base_url": "https://llm.test",
            "model": "test-model",
            "commands": [
                {
                    "name": "提醒",
                    "template": "{time}提醒我{message}",
                    "slots": {
                        "time": "时间",
                        "message": {
                            "description": "内容",
                            "required": False,
                        },
                    },
                },
                {"name": "看图", "template": "看图"},
            ],
        },
        "emit_extra": True,
        "append_notice": False,
        "skip_non_text": True,
    }


def make_offer(
    content: str, message_type: str = "text", sender: str = "张三"
) -> Offer:
    return Offer(
        offer_id="offer-1",
        dispatch_id="dispatch-1",
        pinned=False,
        deadline_ms=5000,
        pin=None,
        content=content,
        sender=sender,
        message={"id": "m-1", "type": message_type, "content": content},
    )


class FakeLLM:
    def __init__(self, result=None, error=None) -> None:
        self.result = result
        self.error = error
        self.calls: list[str] = []
        self.contexts: list[str] = []

    async def rewrite(self, text: str, *, context: str = ""):
        self.calls.append(text)
        self.contexts.append(context)
        if self.error is not None:
            raise self.error
        return self.result


class FakeMemory:
    def __init__(self, context: str = "") -> None:
        self.context = context
        self.users: list[dict] = []
        self.replies: list[tuple] = []
        self.context_calls: list[tuple] = []
        self.closed = False

    async def record_user(self, settings, **kwargs) -> None:
        self.users.append(kwargs)

    async def record_bot_reply(self, settings, reply, chat) -> None:
        self.replies.append((reply, chat))

    async def context_text(self, settings, chat, app_id) -> str:
        self.context_calls.append((chat, app_id))
        return self.context

    async def close(self) -> None:
        self.closed = True


class DispatchAppTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.logger = logging.getLogger("handwechat_dispatch.test")
        self.logger.addHandler(logging.NullHandler())
        self.logger.propagate = False
        self._tmp = tempfile.TemporaryDirectory()
        path = Path(self._tmp.name) / "config.json"
        path.write_text(
            json.dumps(config_dict(), ensure_ascii=False), encoding="utf-8"
        )
        self.store = ConfigStore(path, logger=self.logger)
        self.app = DispatchApp(self.store, logger=self.logger)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def attach(self, fake: FakeLLM, app=None) -> FakeLLM:
        target = self.app if app is None else app

        async def _llm_for(_settings):
            return fake

        target._llm_for = _llm_for
        return fake

    async def test_local_command_skips_llm(self) -> None:
        fake = self.attach(FakeLLM())
        decision = await self.app.on_offer(make_offer("签到"))
        self.assertEqual(fake.calls, [])
        self.assertIsNone(decision.content)

    async def test_bot_command_skips_llm(self) -> None:
        fake = self.attach(FakeLLM())
        decision = await self.app.on_offer(make_offer("@小助手 签到"))
        self.assertEqual(fake.calls, [])
        self.assertEqual(decision.content, "@bot 签到")

    async def test_bot_miss_calls_llm(self) -> None:
        fake = self.attach(
            FakeLLM(
                result=LLMRewrite(
                    content="12:00提醒我吃饭",
                    command="提醒",
                    confidence=0.9,
                    latency_ms=12,
                )
            )
        )
        decision = await self.app.on_offer(make_offer("@小助手 叫我12点吃饭"))
        self.assertEqual(fake.calls, ["叫我12点吃饭"])
        self.assertEqual(decision.content, "@bot 12:00提醒我吃饭")
        self.assertEqual(
            decision.extra["dispatch"]["llm"]["command"], "提醒"
        )
        self.assertEqual(decision.extra["dispatch"]["raw"], "@小助手 叫我12点吃饭")

    async def test_other_user_skips_llm(self) -> None:
        fake = self.attach(FakeLLM())
        decision = await self.app.on_offer(make_offer("@李四 叫我12点吃饭"))
        self.assertEqual(fake.calls, [])
        self.assertIsNone(decision.content)

    async def test_no_mention_skips_llm(self) -> None:
        fake = self.attach(FakeLLM())
        decision = await self.app.on_offer(make_offer("叫我12点吃饭"))
        self.assertEqual(fake.calls, [])
        self.assertIsNone(decision.content)

    async def test_unmatched_passthrough(self) -> None:
        fake = self.attach(FakeLLM(result=None))
        decision = await self.app.on_offer(make_offer("@小助手 今天天气不错"))
        self.assertEqual(fake.calls, ["今天天气不错"])
        self.assertEqual(decision.content, "@bot 今天天气不错")

    async def test_llm_error_passthrough(self) -> None:
        fake = self.attach(FakeLLM(error=LLMError("timeout")))
        decision = await self.app.on_offer(make_offer("@小助手 叫我12点吃饭"))
        self.assertEqual(fake.calls, ["叫我12点吃饭"])
        self.assertEqual(decision.content, "@bot 叫我12点吃饭")

    async def test_non_text_skips_llm(self) -> None:
        fake = self.attach(FakeLLM())
        decision = await self.app.on_offer(
            make_offer("@小助手 叫我12点吃饭", message_type="image")
        )
        self.assertEqual(fake.calls, [])
        self.assertIsNone(decision.content)

    async def test_disabled_llm_skips(self) -> None:
        data = config_dict()
        data["llm"]["enabled"] = False
        path = Path(self._tmp.name) / "config_disabled.json"
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        store = ConfigStore(path, logger=self.logger)
        app = DispatchApp(store, logger=self.logger)

        async def _llm_for(_settings):  # pragma: no cover - 不应被调用
            raise AssertionError("llm 未启用时不应创建客户端")

        app._llm_for = _llm_for
        decision = await app.on_offer(make_offer("@小助手 叫我12点吃饭"))
        self.assertEqual(decision.content, "@bot 叫我12点吃饭")

    def make_name_app(self) -> DispatchApp:
        data = config_dict()
        data["keyword_replace"] = {
            "陈瓜瓜": ["陈瓜V瓜", "陈瓜v瓜", "陈瓜VLL", "陈瓜vLL"],
        }
        path = Path(self._tmp.name) / "config_names.json"
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

        async def _llm_for(_settings):  # pragma: no cover - 不应被调用
            raise AssertionError("这些用例不应调用 llm")

        app = DispatchApp(
            ConfigStore(path, logger=self.logger), logger=self.logger
        )
        app._llm_for = _llm_for
        return app

    async def test_sender_and_mention_corrected(self) -> None:
        app = self.make_name_app()
        decision = await app.on_offer(
            make_offer("@陈瓜V瓜 签到", sender="陈瓜V瓜")
        )
        self.assertEqual(decision.content, "@陈瓜瓜 签到")
        self.assertEqual(decision.sender, "陈瓜瓜")
        self.assertTrue(decision.extra["dispatch"]["keyword_replaced"])

    async def test_glued_unknown_command_rewritten(self) -> None:
        app = self.make_name_app()
        decision = await app.on_offer(
            make_offer("@陈瓜V瓜调教", sender="白面馒头")
        )
        self.assertEqual(decision.content, "@陈瓜瓜调教")
        self.assertIsNone(decision.sender)
        self.assertTrue(decision.extra["dispatch"]["keyword_replaced"])

    async def test_sender_only_corrected(self) -> None:
        app = self.make_name_app()
        decision = await app.on_offer(make_offer("签到", sender="陈瓜v瓜"))
        self.assertIsNone(decision.content)
        self.assertEqual(decision.sender, "陈瓜瓜")

    async def test_non_text_sender_corrected(self) -> None:
        app = self.make_name_app()
        decision = await app.on_offer(
            make_offer("图片", message_type="image", sender="陈瓜VLL")
        )
        self.assertIsNone(decision.content)
        self.assertEqual(decision.sender, "陈瓜瓜")

    async def test_uncorrected_name_passthrough(self) -> None:
        app = self.make_name_app()
        decision = await app.on_offer(make_offer("签到", sender="王五"))
        self.assertIsNone(decision.content)
        self.assertIsNone(decision.sender)

    def make_memory_app(self, *, context: str = ""):
        data = config_dict()
        data["memory"] = {
            "enabled": True,
            "base_url": "http://127.0.0.1:8102",
            "token": "dispatch-memory",
            "timeout_seconds": 0.5,
            "record": True,
            "context_messages": 8,
            "context_chars": 800,
        }
        path = Path(self._tmp.name) / "config_memory.json"
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        memory = FakeMemory(context=context)
        app = DispatchApp(
            ConfigStore(path, logger=self.logger),
            logger=self.logger,
            memory=memory,
            context_getter=lambda: SimpleNamespace(
                chat_title="测试群聊（2）", chat_type="group"
            ),
        )
        return app, memory

    async def test_memory_records_normalized_message(self) -> None:
        app, memory = self.make_memory_app()
        await app.on_offer(make_offer("签到", sender="张三"))
        self.assertEqual(len(memory.users), 1)
        record = memory.users[0]
        self.assertEqual(record["chat"], "测试群聊（2）")
        self.assertEqual(record["chat_type"], "group")
        self.assertEqual(record["sender"], "张三")
        self.assertEqual(record["content"], "签到")
        self.assertEqual(record["message_id"], "m-1")

    async def test_memory_records_rewritten_content(self) -> None:
        app, memory = self.make_memory_app()
        await app.on_offer(make_offer("@小助手 签到"))
        self.assertEqual(memory.users[0]["content"], "@bot 签到")

    async def test_memory_context_goes_to_llm(self) -> None:
        app, memory = self.make_memory_app(context="张三：上次说的那个")
        fake = self.attach(FakeLLM(result=None), app)
        decision = await app.on_offer(make_offer("@小助手 再提醒一次"))
        self.assertEqual(
            memory.context_calls, [("测试群聊（2）", "dispatch")]
        )
        self.assertEqual(fake.contexts, ["张三：上次说的那个"])
        self.assertEqual(decision.content, "@bot 再提醒一次")

    async def test_memory_disabled_skips(self) -> None:
        app, memory = self.make_memory_app()
        data = config_dict()
        path = Path(self._tmp.name) / "config_memory_off.json"
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        app.store = ConfigStore(path, logger=self.logger)
        self.attach(FakeLLM(result=None), app)
        await app.on_offer(make_offer("@小助手 再提醒一次"))
        self.assertEqual(memory.users, [])
        self.assertEqual(memory.context_calls, [])

    async def test_bot_reply_recorded(self) -> None:
        app, memory = self.make_memory_app()
        reply = SimpleNamespace(
            reply_id="b1",
            chat_title="测试群聊（2）",
            chat_type="group",
            text="签到成功",
            images=(),
            item_app="checkin",
            app_id="checkin",
            completed_at="2026-12-01T10:00:01+08:00",
            sent_at="2026-12-01T10:00:00+08:00",
            item_id="i1",
            part_index=0,
            status="success",
        )
        await app.on_bot_reply(reply)
        self.assertEqual(memory.replies, [(reply, "测试群聊（2）")])


if __name__ == "__main__":
    unittest.main()
