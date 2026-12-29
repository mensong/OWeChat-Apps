# -*- coding: utf-8 -*-
"""启动横幅测试。"""

from __future__ import annotations

import io
import re
from dataclasses import replace

from handwechat_memory.banner import (
    LOGO,
    WIDTH,
    StartupBanner,
    build_banner,
    display_width,
)
from handwechat_memory.config import MemoryConfig

ANSI = re.compile(r"\x1b\[[0-9;]*m")


def plain(text: str) -> str:
    return ANSI.sub("", text)


def test_logo_lines_fit_width() -> None:
    widths = [display_width(line) for line in LOGO]
    assert max(widths) == WIDTH
    assert all(width <= WIDTH for width in widths)


def test_banner_stays_within_logo_width() -> None:
    lines = build_banner(MemoryConfig(), "config.json")
    assert max(display_width(line) for line in lines) <= WIDTH


def test_banner_shows_effective_config() -> None:
    config = replace(MemoryConfig(), host="0.0.0.0", port=8200)
    text = "\n".join(build_banner(config, "config.json"))
    assert "0.0.0.0:8200" in text
    assert "data\\memory.db" in text or "data/memory.db" in text
    assert "0 个" in text
    assert "config.json" in text
    assert "/v1/chat/completions" in text


def test_banner_hides_credentials() -> None:
    config = replace(
        MemoryConfig(), llm=replace(MemoryConfig().llm, api_key="secret-key-123")
    )
    text = "\n".join(build_banner(config, "config.json"))
    assert "secret-key-123" not in text
    assert "已配置" in text


def test_no_ansi_codes_without_color() -> None:
    text = "\n".join(build_banner(MemoryConfig(), "config.json", color=False))
    assert "\x1b[" not in text


def test_color_codes_keep_layout() -> None:
    colored = build_banner(MemoryConfig(), "config.json", color=True)
    plain_lines = build_banner(MemoryConfig(), "config.json", color=False)
    assert any("\x1b[" in line for line in colored)
    assert [plain(line) for line in colored] == plain_lines


def test_ascii_fallback_is_pure_ascii() -> None:
    lines = build_banner(MemoryConfig(), "config.json", unicode_ok=False, cjk_ok=False)
    text = "\n".join(lines)
    text.encode("ascii")
    assert "MEMORY" in text


def test_legacy_encoding_fallback_is_gbk_safe() -> None:
    lines = build_banner(MemoryConfig(), "config.json", unicode_ok=False, cjk_ok=True)
    for line in lines:
        plain(line).encode("gbk")


def test_startup_banner_reports_ready() -> None:
    stream = io.StringIO()
    banner = StartupBanner(stream, MemoryConfig(), "config.json")
    banner.show()
    banner.ready("http://127.0.0.1:8102")
    output = stream.getvalue()
    assert "MEMORY" in output
    assert "已就绪" in output
    assert "http://127.0.0.1:8102" in output
