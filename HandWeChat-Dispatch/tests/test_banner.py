# -*- coding: utf-8 -*-
"""启动横幅测试。"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from handwechat_dispatch import __version__
from handwechat_dispatch.banner import LOGO, render_startup
from handwechat_dispatch.config import load_config


def make_config():
    data = {
        "gateway": {
            "url": "ws://127.0.0.1:8100/api/v1/gateway/ws/app",
            "app_id": "dispatch",
            "token": "secret-token",
            "reconnect_seconds": 3.0,
        },
        "bot_names": ["小助手"],
        "commands": {"签到": {"aliases": ["signin"]}},
    }
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "config.json"
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return load_config(path)


class RenderStartupTest(unittest.TestCase):
    def test_contains_startup_fields(self) -> None:
        config = make_config()
        text = render_startup(config)
        self.assertIn(LOGO, text)
        self.assertIn(__version__, text)
        self.assertIn(config.gateway.url, text)
        self.assertIn("dispatch", text)
        self.assertIn("小助手", text)
        self.assertIn("1 / 2（regex 0）", text)

    def test_token_not_printed(self) -> None:
        config = make_config()
        self.assertNotIn(config.gateway.token, render_startup(config))


if __name__ == "__main__":
    unittest.main()
