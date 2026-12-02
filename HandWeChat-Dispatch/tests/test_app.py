# -*- coding: utf-8 -*-
"""DispatchApp 归一与 LLM 触发条件测试。"""

from __future__ import annotations

import json
import logging
from pathlib import Path
import tempfile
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


def make_offer(content: str, message_type: str = "text") -> Offer:
    return Offer(
        offer_id="offer-1",
        dispatch_id="dispatch-1",
        pinned=False,
        deadline_ms=5000,
        pin=None,
        content=content,
        sender="张三",
        message={"id": "m-1", "type": message_type, "content": content},
    )


class FakeLLM:
    def __init__(self, result=None, error=None) -> None:
        self.result = result
        self.error = error
        self.calls: list[str] = []

    async def rewrite(self, text: str):
        self.calls.append(text)
        if self.error is not None:
            raise self.error
        return self.result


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

    def attach(self, fake: FakeLLM) -> FakeLLM:
        async def _llm_for(_settings):
            return fake

        self.app._llm_for = _llm_for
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


if __name__ == "__main__":
    unittest.main()
