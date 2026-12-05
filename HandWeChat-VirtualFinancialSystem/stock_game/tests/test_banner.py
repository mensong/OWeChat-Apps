# -*- coding: utf-8 -*-
"""启动横幅测试。"""

from __future__ import annotations

import io
import re

from stock_game.banner import (LOGO, WIDTH, StartupBanner, build_banner,
                               display_width)
from stock_game.config import AppConfig

ANSI = re.compile(r"\x1b\[[0-9;]*m")


def plain(text: str) -> str:
    return ANSI.sub("", text)


def test_logo_lines_fit_width() -> None:
    widths = [display_width(line) for line in LOGO]
    assert all(width <= WIDTH for width in widths)


def test_banner_stays_within_logo_width() -> None:
    lines = build_banner(AppConfig(), "config.json", 8)
    assert max(display_width(line) for line in lines) <= WIDTH


def test_banner_shows_effective_config() -> None:
    config = AppConfig()
    config.gateway_url = "ws://10.0.0.2:8100/ws"
    config.app_id = "stock-game-test"
    text = "\n".join(build_banner(config, "config.json", 8))
    assert "ws://10.0.0.2:8100/ws" in text
    assert "stock-game-test" in text
    assert "config.json" in text
    assert "8 支" in text


def test_no_ansi_codes_without_color() -> None:
    text = "\n".join(build_banner(AppConfig(), "config.json", 8, color=False))
    assert "\x1b[" not in text


def test_color_codes_keep_layout() -> None:
    colored = build_banner(AppConfig(), "config.json", 8, color=True)
    plain_lines = build_banner(AppConfig(), "config.json", 8, color=False)
    assert any("\x1b[" in line for line in colored)
    assert [plain(line) for line in colored] == plain_lines


def test_ascii_fallback_is_pure_ascii() -> None:
    lines = build_banner(AppConfig(), "config.json", 8,
                         unicode_ok=False, cjk_ok=False)
    text = "\n".join(lines)
    text.encode("ascii")
    assert "S T O C K" in text


def test_legacy_encoding_fallback_is_gbk_safe() -> None:
    lines = build_banner(AppConfig(), "config.json", 8,
                         unicode_ok=False, cjk_ok=True)
    for line in lines:
        plain(line).encode("gbk")


def test_startup_banner_reports_connection() -> None:
    stream = io.StringIO()
    banner = StartupBanner(stream, AppConfig(), "config.json", 8)
    banner.show()
    banner.connected("测试群", True)
    output = stream.getvalue()
    assert "STOCK GAME" in output
    assert "已连接" in output
    assert "测试群" in output
