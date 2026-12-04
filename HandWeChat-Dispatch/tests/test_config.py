# -*- coding: utf-8 -*-
"""配置加载与热加载测试。"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import tempfile
import unittest

from handwechat_dispatch.config import ConfigStore, load_config
from handwechat_dispatch.normalize import ConfigError


def config_dict() -> dict:
    return {
        "gateway": {
            "url": "ws://127.0.0.1:8100/api/v1/gateway/ws/app",
            "app_id": "dispatch",
            "token": "dispatch-token",
        },
        "bot_names": ["小助手"],
        "canonical_mention": "@bot",
        "mention": {"any_name": True, "no_space_split": "suffix"},
        "normalize": {"ignore_case": True, "remove_all_spaces": True},
        "commands": {
            "签到": {"aliases": ["signin", "签 到"]},
            "帮助": {"aliases": ["help"], "require_bot_mention": True},
        },
        "regex_aliases": [],
        "emit_extra": True,
        "append_notice": False,
        "skip_non_text": True,
    }


def write_config(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))


class LoadConfigTest(unittest.TestCase):
    def test_load(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            write_config(path, config_dict())
            config = load_config(path)
            self.assertEqual(config.gateway.app_id, "dispatch")
            self.assertEqual(
                config.normalizer.normalize("signin").content, "签到"
            )

    def test_names_corrections(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            data = config_dict()
            data["keyword_replace"] = {"陈瓜瓜": ["陈瓜V瓜"]}
            write_config(path, data)
            config = load_config(path)
            self.assertEqual(
                config.normalizer.normalize("@陈瓜V瓜 签到").content,
                "@陈瓜瓜 签到",
            )
            self.assertEqual(
                config.normalizer.replace_keywords("陈瓜V瓜"), "陈瓜瓜"
            )

    def test_default_gateway_values(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            data = config_dict()
            data.pop("gateway")
            write_config(path, data)
            config = load_config(path)
            self.assertEqual(config.gateway.app_id, "dispatch")
            self.assertEqual(
                config.gateway.url,
                "ws://127.0.0.1:8100/api/v1/gateway/ws/app",
            )

    def test_unknown_top_field(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            data = config_dict()
            data["unknown"] = 1
            write_config(path, data)
            with self.assertRaises(ConfigError):
                load_config(path)

    def test_invalid_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text("{", encoding="utf-8")
            with self.assertRaises(ConfigError):
                load_config(path)

    def test_memory_defaults_off(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            write_config(path, config_dict())
            memory = load_config(path).memory
            self.assertFalse(memory.enabled)
            self.assertEqual(memory.base_url, "http://127.0.0.1:8102")
            self.assertEqual(memory.context_messages, 8)
            self.assertEqual(memory.context_chars, 800)

    def test_memory_parsed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            data = config_dict()
            data["memory"] = {
                "enabled": True,
                "base_url": "http://127.0.0.1:8102",
                "token": "t",
                "timeout_seconds": 0.3,
                "record": False,
                "context_messages": 4,
                "context_chars": 400,
            }
            write_config(path, data)
            memory = load_config(path).memory
            self.assertTrue(memory.enabled)
            self.assertFalse(memory.record)
            self.assertEqual(memory.context_messages, 4)
            self.assertEqual(memory.timeout_seconds, 0.3)

    def test_memory_requires_http_url_when_enabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            data = config_dict()
            data["memory"] = {"enabled": True, "base_url": "127.0.0.1:8102"}
            write_config(path, data)
            with self.assertRaises(ConfigError):
                load_config(path)


class ConfigStoreTest(unittest.TestCase):
    def setUp(self) -> None:
        self.logger = logging.getLogger("handwechat_dispatch.test")
        self.logger.addHandler(logging.NullHandler())
        self.logger.propagate = False

    def test_hot_reload(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            write_config(path, config_dict())
            store = ConfigStore(path, logger=self.logger)
            self.assertEqual(
                store.current().normalizer.normalize("signin").content, "签到"
            )

            data = config_dict()
            data["commands"]["签到"]["aliases"] = ["hi"]
            write_config(path, data)

            self.assertEqual(
                store.current().normalizer.normalize("hi").content, "签到"
            )
            self.assertFalse(
                store.current().normalizer.normalize("signin").changed
            )

    def test_invalid_reload_keeps_old_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            write_config(path, config_dict())
            store = ConfigStore(path, logger=self.logger)

            path.write_text("{", encoding="utf-8")
            stat = path.stat()
            os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000_000))

            config = store.current()
            self.assertEqual(
                config.normalizer.normalize("signin").content, "签到"
            )


if __name__ == "__main__":
    unittest.main()
