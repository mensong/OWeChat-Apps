# -*- coding: utf-8 -*-
import io

from handwechat_llm.banner import print_banner, render_banner
from handwechat_llm.config import config_from_dict


def _config(tmp_path):
    data = {
        "gateway": {
            "url": "ws://127.0.0.1:8100/api/v1/gateway/ws/app",
            "app_id": "llm-chat",
            "token": "t",
        },
        "bot": {"names": ["饭人休闲传", "小助手"]},
        "llm": {"base_url": "https://llm.local", "model": "m", "api_key": "k"},
    }
    return config_from_dict(data, tmp_path)


def test_banner_contains_startup_info(tmp_path):
    text = render_banner(_config(tmp_path))
    assert "HandWeChat-LLM" in text
    assert "ws://127.0.0.1:8100/api/v1/gateway/ws/app" in text
    assert "app_id=llm-chat" in text
    assert "@饭人休闲传 / @小助手" in text
    assert "https://llm.local/v1/chat/completions" in text
    assert "全部匹配" in text


def test_ascii_logo_has_no_block_characters(tmp_path):
    text = render_banner(_config(tmp_path), ascii_logo=True)
    assert "█" not in text
    assert "╗" not in text


def test_print_banner_falls_back_on_ascii_stream(tmp_path):
    stream = io.TextIOWrapper(io.BytesIO(), encoding="ascii")
    print_banner(_config(tmp_path), stream)
    output = stream.buffer.getvalue().decode("ascii")
    assert "HandWeChat-LLM" in output
    assert "█" not in output


def test_print_banner_writes_unicode_on_utf8_stream(tmp_path):
    stream = io.StringIO()
    print_banner(_config(tmp_path), stream)
    assert "█" in stream.getvalue()
