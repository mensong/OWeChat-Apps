# -*- coding: utf-8 -*-
"""启动画面渲染测试。"""

from image_reply.banner import LOGO, print_banner, render_banner


def make_config(**overrides):
    config = {
        "app_id": "images",
        "token": "images-token",
        "url": "ws://127.0.0.1:8100/api/v1/gateway/ws/app",
        "log_path": None,
        "image_dir": "D:/Files/Images",
        "bot_names": ["饭人休闲传"],
        "command": "看图",
    }
    config.update(overrides)
    return config


def test_render_shows_logo_and_startup_fields():
    text = render_banner(make_config(), image_count=128)

    assert LOGO in text
    assert "images" in text
    assert "ws://127.0.0.1:8100/api/v1/gateway/ws/app" in text
    assert "@饭人休闲传 看图" in text
    assert "D:/Files/Images（128 张）" in text
    assert r"看\s*图" in text


def test_render_uses_defaults_for_missing_values():
    config = {"app_id": "images", "bot_names": ["bot"], "command": "看图"}

    text = render_banner(config)

    assert "127.0.0.1:8100" in text
    assert "未配置" in text


def test_print_banner_has_no_ansi_when_not_tty(capsys):
    print_banner(make_config(), image_count=3)

    out = capsys.readouterr().out
    assert "\x1b[" not in out
    assert "HandWeChat · 看图" in out
    assert "（3 张）" in out


def test_print_banner_appends_plain_copy_to_log(tmp_path, capsys):
    log_path = tmp_path / "logs" / "images.log"

    print_banner(make_config(log_path=str(log_path)), image_count=5)

    content = log_path.read_text(encoding="utf-8")
    assert "\x1b[" not in content
    assert LOGO in content
    assert "（5 张）" in content
