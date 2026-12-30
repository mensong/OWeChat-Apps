# -*- coding: utf-8 -*-
"""build_client 配置装配测试。"""

import pytest

from image_reply.app import build_client


def make_config(**overrides):
    config = {
        "app_id": "images",
        "token": "images-token",
        "url": "ws://127.0.0.1:8100/api/v1/gateway/ws/app",
        "image_dir": "images",
        "bot_names": ["bot"],
        "command": "看图",
        "reply_text": "看图",
    }
    config.update(overrides)
    return config


def test_builds_client_with_regex_rule(tmp_path):
    client = build_client(make_config(image_dir=str(tmp_path)))

    assert client.app_id == "images"
    assert client.rules == [{"regex": "看\\s*图"}]
    assert client.on_offer is not None


def test_requires_image_dir():
    config = make_config()
    config.pop("image_dir")
    with pytest.raises(ValueError, match="image_dir"):
        build_client(config)


def test_requires_bot_names():
    with pytest.raises(ValueError, match="bot_names"):
        build_client(make_config(bot_names=[]))
