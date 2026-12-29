# -*- coding: utf-8 -*-
import json

from handwechat_memory.config import LLMSettings, config_from_dict
from handwechat_memory.llm import Summarizer


def test_config_enable_thinking_default_and_override():
    assert LLMSettings().enable_thinking is False
    config = config_from_dict(
        {
            "llm": {
                "base_url": "http://llm.local",
                "model": "m",
                "enable_thinking": True,
            },
            "compression": {"enabled": False},
        },
        ".",
    )
    assert config.llm.enable_thinking is True


def test_complete_sends_enable_thinking_false(monkeypatch):
    captured: list[bytes] = []

    def fake_post(self, headers, payload):
        captured.append(payload)
        return json.dumps(
            {"choices": [{"message": {"content": "摘要"}}]}
        ).encode("utf-8")

    monkeypatch.setattr(Summarizer, "_post", fake_post)
    settings = LLMSettings(base_url="http://llm.local", model="m")
    content = Summarizer(settings).complete(
        [{"role": "user", "content": "hi"}]
    )
    assert content == "摘要"
    body = json.loads(captured[0].decode("utf-8"))
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
