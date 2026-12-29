# -*- coding: utf-8 -*-
"""LLM 归一与配置校验测试。"""

from __future__ import annotations

import contextlib
import json
from pathlib import Path
import tempfile
import unittest

import httpx

from handwechat_dispatch.config import load_config
from handwechat_dispatch.llm import (
    IntentCommand,
    IntentSlot,
    LLMError,
    LLMNormalizer,
    LLMSettings,
)
from handwechat_dispatch.normalize import ConfigError


def make_settings(**overrides) -> LLMSettings:
    data = {
        "enabled": True,
        "base_url": "http://llm.test",
        "chat_path": "/v1/chat/completions",
        "api_key": "test-key",
        "model": "test-model",
        "timeout_seconds": 2.0,
        "min_confidence": 0.5,
        "cache_size": 8,
        "commands": (
            IntentCommand(
                name="提醒",
                template="{time}提醒我{message}",
                slots=(
                    IntentSlot(name="time", required=True),
                    IntentSlot(name="message", required=False),
                ),
            ),
            IntentCommand(name="查询提醒", template="我的提醒"),
            IntentCommand(name="看图", template="看图"),
        ),
    }
    data.update(overrides)
    return LLMSettings(**data)


def completion(payload: dict) -> httpx.Response:
    content = json.dumps(payload, ensure_ascii=False)
    return httpx.Response(
        200, json={"choices": [{"message": {"content": content}}]}
    )


class Recorder:
    def __init__(self, responses) -> None:
        self.responses = list(responses)
        self.requests: list[dict] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(json.loads(request.content))
        if len(self.responses) == 1:
            return self.responses[0]
        return self.responses.pop(0)


@contextlib.asynccontextmanager
async def make_normalizer(handler, **overrides):
    settings = make_settings(**overrides)
    normalizer = LLMNormalizer(
        settings, transport=httpx.MockTransport(handler)
    )
    try:
        yield normalizer
    finally:
        await normalizer.close()


class LLMRewriteTest(unittest.IsolatedAsyncioTestCase):
    async def test_reminder(self) -> None:
        recorder = Recorder(
            [
                completion(
                    {
                        "matched": True,
                        "command": "提醒",
                        "confidence": 0.9,
                        "slots": {"time": "12:00", "message": "吃饭"},
                    }
                )
            ]
        )
        async with make_normalizer(recorder) as normalizer:
            rewrite = await normalizer.rewrite("12:00叫我吃饭")
        self.assertIsNotNone(rewrite)
        self.assertEqual(rewrite.content, "12:00提醒我吃饭")
        self.assertEqual(rewrite.command, "提醒")
        self.assertEqual(
            recorder.requests[0]["chat_template_kwargs"],
            {"enable_thinking": False},
        )

    async def test_dotted_time_is_normalized(self) -> None:
        recorder = Recorder(
            [
                completion(
                    {
                        "matched": True,
                        "command": "提醒",
                        "confidence": 0.9,
                        "slots": {"time": "9.59", "message": "吃饭"},
                    }
                )
            ]
        )
        async with make_normalizer(recorder) as normalizer:
            rewrite = await normalizer.rewrite("9.59吃饭闹钟")
        self.assertIsNotNone(rewrite)
        self.assertEqual(rewrite.content, "9:59提醒我吃饭")

    async def test_chinese_dotted_time_is_normalized(self) -> None:
        recorder = Recorder(
            [
                completion(
                    {
                        "matched": True,
                        "command": "提醒",
                        "confidence": 0.9,
                        "slots": {"time": "12：30", "message": "开会"},
                    }
                )
            ]
        )
        async with make_normalizer(recorder) as normalizer:
            rewrite = await normalizer.rewrite("中午开会")
        self.assertIsNotNone(rewrite)
        self.assertEqual(rewrite.content, "12:30提醒我开会")

    async def test_relative_day_kept(self) -> None:
        recorder = Recorder(
            [
                completion(
                    {
                        "matched": True,
                        "command": "提醒",
                        "confidence": 0.9,
                        "slots": {"time": "明天8:30", "message": "开会"},
                    }
                )
            ]
        )
        async with make_normalizer(recorder) as normalizer:
            rewrite = await normalizer.rewrite("明天开会")
        self.assertIsNotNone(rewrite)
        self.assertEqual(rewrite.content, "明天8:30提醒我开会")

    async def test_empty_optional_message(self) -> None:
        recorder = Recorder(
            [
                completion(
                    {
                        "matched": True,
                        "command": "提醒",
                        "confidence": 0.9,
                        "slots": {"time": "12:00", "message": ""},
                    }
                )
            ]
        )
        async with make_normalizer(recorder) as normalizer:
            rewrite = await normalizer.rewrite("12点提醒")
        self.assertIsNotNone(rewrite)
        self.assertEqual(rewrite.content, "12:00提醒我")

    async def test_query_reminders(self) -> None:
        recorder = Recorder(
            [
                completion(
                    {
                        "matched": True,
                        "command": "查询提醒",
                        "confidence": 0.9,
                        "slots": {},
                    }
                )
            ]
        )
        async with make_normalizer(recorder) as normalizer:
            rewrite = await normalizer.rewrite("我设了哪些提醒")
        self.assertIsNotNone(rewrite)
        self.assertEqual(rewrite.content, "我的提醒")

    async def test_image(self) -> None:
        recorder = Recorder(
            [
                completion(
                    {
                        "matched": True,
                        "command": "看图",
                        "confidence": 0.9,
                        "slots": {},
                    }
                )
            ]
        )
        async with make_normalizer(recorder) as normalizer:
            rewrite = await normalizer.rewrite("来张图")
        self.assertIsNotNone(rewrite)
        self.assertEqual(rewrite.content, "看图")

    async def test_unmatched(self) -> None:
        recorder = Recorder([completion({"matched": False})])
        async with make_normalizer(recorder) as normalizer:
            rewrite = await normalizer.rewrite("今天天气怎么样")
        self.assertIsNone(rewrite)

    async def test_low_confidence(self) -> None:
        recorder = Recorder(
            [
                completion(
                    {
                        "matched": True,
                        "command": "提醒",
                        "confidence": 0.2,
                        "slots": {"time": "12:00"},
                    }
                )
            ]
        )
        async with make_normalizer(recorder) as normalizer:
            rewrite = await normalizer.rewrite("12点")
        self.assertIsNone(rewrite)

    async def test_unknown_command_raises(self) -> None:
        recorder = Recorder(
            [
                completion(
                    {
                        "matched": True,
                        "command": "未知指令",
                        "confidence": 0.9,
                        "slots": {},
                    }
                )
            ]
        )
        async with make_normalizer(recorder) as normalizer:
            with self.assertRaises(LLMError):
                await normalizer.rewrite("随便")

    async def test_missing_required_slot_raises(self) -> None:
        recorder = Recorder(
            [
                completion(
                    {
                        "matched": True,
                        "command": "提醒",
                        "confidence": 0.9,
                        "slots": {"message": "吃饭"},
                    }
                )
            ]
        )
        async with make_normalizer(recorder) as normalizer:
            with self.assertRaises(LLMError):
                await normalizer.rewrite("吃饭")

    async def test_invalid_json_raises(self) -> None:
        recorder = Recorder(
            [httpx.Response(200, json={"choices": [{"message": {"content": "不是 JSON"}}]})]
        )
        async with make_normalizer(recorder) as normalizer:
            with self.assertRaises(LLMError):
                await normalizer.rewrite("随便")

    async def test_single_quote_json_tolerated(self) -> None:
        content = (
            "{'matched': True, 'command': '看图', 'confidence': 0.9, "
            "'slots': {}}"
        )
        recorder = Recorder(
            [httpx.Response(200, json={"choices": [{"message": {"content": content}}]})]
        )
        async with make_normalizer(recorder) as normalizer:
            rewrite = await normalizer.rewrite("来张图")
        self.assertIsNotNone(rewrite)
        self.assertEqual(rewrite.content, "看图")

    async def test_bare_key_json_tolerated(self) -> None:
        content = (
            '{matched: true, command: "看图", confidence: 0.9, slots: {}}'
        )
        recorder = Recorder(
            [httpx.Response(200, json={"choices": [{"message": {"content": content}}]})]
        )
        async with make_normalizer(recorder) as normalizer:
            rewrite = await normalizer.rewrite("来张图")
        self.assertIsNotNone(rewrite)
        self.assertEqual(rewrite.content, "看图")

    async def test_http_error_raises(self) -> None:
        recorder = Recorder([httpx.Response(500, text="boom")])
        async with make_normalizer(recorder) as normalizer:
            with self.assertRaises(LLMError):
                await normalizer.rewrite("随便")

    async def test_cache_hit(self) -> None:
        recorder = Recorder(
            [
                completion(
                    {
                        "matched": True,
                        "command": "看图",
                        "confidence": 0.9,
                        "slots": {},
                    }
                )
            ]
        )
        async with make_normalizer(recorder) as normalizer:
            first = await normalizer.rewrite("来张图")
            second = await normalizer.rewrite("来张图")
        self.assertEqual(len(recorder.requests), 1)
        self.assertFalse(first.cached)
        self.assertTrue(second.cached)
        self.assertEqual(second.content, "看图")

    async def test_time_slot_not_cached(self) -> None:
        payload = {
            "matched": True,
            "command": "提醒",
            "confidence": 0.9,
            "slots": {"time": "2026-11-18 15:00", "message": "收船"},
        }
        recorder = Recorder([completion(payload), completion(payload)])
        async with make_normalizer(recorder) as normalizer:
            await normalizer.rewrite("6小时后叫我收船")
            await normalizer.rewrite("6小时后叫我收船")
        self.assertEqual(len(recorder.requests), 2)

    async def test_negative_cache(self) -> None:
        recorder = Recorder([completion({"matched": False})])
        async with make_normalizer(recorder) as normalizer:
            self.assertIsNone(await normalizer.rewrite("天气"))
            self.assertIsNone(await normalizer.rewrite("天气"))
        self.assertEqual(len(recorder.requests), 1)

    async def test_prompt_contains_catalog(self) -> None:
        recorder = Recorder([completion({"matched": False})])
        async with make_normalizer(recorder) as normalizer:
            await normalizer.rewrite("随便")
        messages = recorder.requests[0]["messages"]
        system = messages[0]["content"]
        user = messages[1]["content"]
        self.assertIn("提醒", system)
        self.assertIn("看图", system)
        self.assertIn("随便", user)
        self.assertIn("当前时间", user)
        self.assertIn("相对时间换算示例", user)

    async def test_disabled_returns_none(self) -> None:
        recorder = Recorder([completion({"matched": False})])
        async with make_normalizer(recorder, enabled=False) as normalizer:
            self.assertIsNone(await normalizer.rewrite("来张图"))
        self.assertEqual(recorder.requests, [])

    async def test_too_long_skipped(self) -> None:
        recorder = Recorder([completion({"matched": False})])
        async with make_normalizer(recorder, max_input_chars=5) as normalizer:
            self.assertIsNone(await normalizer.rewrite("一二三四五六"))
        self.assertEqual(recorder.requests, [])


def llm_config_dict(**llm_overrides) -> dict:
    llm = {
        "enabled": True,
        "base_url": "https://llm.test",
        "model": "test-model",
        "commands": [
            {
                "name": "提醒",
                "template": "{time}提醒我{message}",
                "slots": {
                    "time": "时间",
                    "message": {"description": "内容", "required": False},
                },
            }
        ],
    }
    llm.update(llm_overrides)
    return {
        "bot_names": ["小助手"],
        "commands": {"签到": {"aliases": []}},
        "llm": llm,
    }


class LLMConfigTest(unittest.TestCase):
    def load(self, data: dict):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(
                json.dumps(data, ensure_ascii=False), encoding="utf-8"
            )
            return load_config(path)

    def test_default_disabled(self) -> None:
        config = self.load(
            {"bot_names": ["小助手"], "commands": {"签到": {"aliases": []}}}
        )
        self.assertFalse(config.llm.enabled)

    def test_parse(self) -> None:
        config = self.load(llm_config_dict())
        self.assertTrue(config.llm.enabled)
        self.assertEqual(config.llm.model, "test-model")
        self.assertEqual(len(config.llm.commands), 1)
        command = config.llm.commands[0]
        self.assertEqual(command.template, "{time}提醒我{message}")
        self.assertFalse(command.slots[1].required)
        self.assertFalse(config.llm.enable_thinking)

    def test_enable_thinking_override(self) -> None:
        config = self.load(llm_config_dict(enable_thinking=True))
        self.assertTrue(config.llm.enable_thinking)

    def test_enabled_without_commands(self) -> None:
        with self.assertRaises(ConfigError):
            self.load(llm_config_dict(commands=[]))

    def test_unknown_field(self) -> None:
        with self.assertRaises(ConfigError):
            self.load(llm_config_dict(unknown=1))

    def test_template_with_undeclared_slot(self) -> None:
        with self.assertRaises(ConfigError):
            self.load(
                llm_config_dict(
                    commands=[
                        {
                            "name": "提醒",
                            "template": "{time}提醒我{message}",
                            "slots": {"time": "时间"},
                        }
                    ]
                )
            )

    def test_duplicate_command(self) -> None:
        with self.assertRaises(ConfigError):
            self.load(
                llm_config_dict(
                    commands=[
                        {"name": "提醒", "template": "a"},
                        {"name": "提醒", "template": "b"},
                    ]
                )
            )

    def test_invalid_base_url(self) -> None:
        with self.assertRaises(ConfigError):
            self.load(llm_config_dict(base_url="llm.test"))

    def test_missing_model(self) -> None:
        with self.assertRaises(ConfigError):
            self.load(llm_config_dict(model=""))


if __name__ == "__main__":
    unittest.main()
