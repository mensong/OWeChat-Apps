# -*- coding: utf-8 -*-
"""启动横幅测试。"""

from __future__ import annotations

import io
import re

from monopoly.banner import (
    LOGO,
    WIDTH,
    StartupBanner,
    build_banner,
    display_width,
)
from monopoly.config import AppConfig

ANSI = re.compile(r"\x1b\[[0-9;]*m")


def plain(text: str) -> str:
    return ANSI.sub("", text)


def test_logo_lines_fit_width() -> None:
    widths = [display_width(line) for line in LOGO]
    assert max(widths) == WIDTH
    assert all(width <= WIDTH for width in widths)


def test_banner_stays_within_logo_width() -> None:
    lines = build_banner(AppConfig(), "config.json")
    assert max(display_width(line) for line in lines) <= WIDTH


def test_banner_shows_effective_config() -> None:
    config = AppConfig()
    config.gateway_url = "ws://10.0.0.2:8100/ws"
    config.app_id = "monopoly-test"
    text = "\n".join(build_banner(config, "config.json"))
    assert "ws://10.0.0.2:8100/ws" in text
    assert "monopoly-test" in text
    assert "config.json" in text


def test_no_ansi_codes_without_color() -> None:
    text = "\n".join(build_banner(AppConfig(), "config.json", color=False))
    assert "\x1b[" not in text


def test_color_codes_keep_layout() -> None:
    colored = build_banner(AppConfig(), "config.json", color=True)
    plain_lines = build_banner(AppConfig(), "config.json", color=False)
    assert any("\x1b[" in line for line in colored)
    assert [plain(line) for line in colored] == plain_lines


def test_ascii_fallback_is_pure_ascii() -> None:
    lines = build_banner(AppConfig(), "config.json", unicode_ok=False, cjk_ok=False)
    text = "\n".join(lines)
    text.encode("ascii")
    assert "MONOPOLY" in text


def test_legacy_encoding_fallback_is_gbk_safe() -> None:
    lines = build_banner(AppConfig(), "config.json", unicode_ok=False, cjk_ok=True)
    for line in lines:
        plain(line).encode("gbk")


def test_startup_banner_reports_connection() -> None:
    stream = io.StringIO()
    banner = StartupBanner(stream, AppConfig(), "config.json")
    banner.show()
    banner.connected("测试群", True)
    output = stream.getvalue()
    assert "MONOPOLY" in output
    assert "已连接" in output
    assert "测试群" in output
