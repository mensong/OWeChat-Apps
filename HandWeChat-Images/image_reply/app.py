# -*- coding: utf-8 -*-
"""装配 GatewayClient。"""

from __future__ import annotations

import re
from pathlib import Path

from handwechat_gateway_sdk import GatewayClient

from .handler import ImageReplyApp
from .picker import ImagePicker

DEFAULT_URL = "ws://127.0.0.1:8100/api/v1/gateway/ws/app"
DEFAULT_EXTENSIONS = (".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp")
DEFAULT_MAX_BYTES = 10 * 1024 * 1024
DEFAULT_COMMAND = "看图"


def command_regex(command: str) -> str:
    """容忍 OCR 在命令字符之间插入空白。"""
    return r"\s*".join(re.escape(ch) for ch in command)


def build_picker(config: dict) -> ImagePicker:
    image_dir = config.get("image_dir")
    if not image_dir:
        raise ValueError("config.image_dir 未配置")

    return ImagePicker(
        root=Path(image_dir).expanduser(),
        extensions=config.get("image_extensions") or DEFAULT_EXTENSIONS,
        max_bytes=int(config.get("max_image_bytes") or DEFAULT_MAX_BYTES),
        avoid_last=bool(config.get("avoid_last", True)),
    )


def build_client(
    config: dict, picker: ImagePicker | None = None
) -> GatewayClient:
    bot_names = [name for name in config.get("bot_names") or [] if name]
    if not bot_names:
        raise ValueError("config.bot_names 未配置")

    command = config.get("command") or DEFAULT_COMMAND
    if not command:
        raise ValueError("config.command 不能为空")

    if picker is None:
        picker = build_picker(config)

    reply_text = config.get("reply_text", DEFAULT_COMMAND)
    handler = ImageReplyApp(
        bot_names=bot_names,
        command=command,
        reply_text="" if reply_text is None else str(reply_text),
        picker=picker,
    )
    client = GatewayClient(
        app_id=config["app_id"],
        token=config.get("token", ""),
        url=config.get("url") or DEFAULT_URL,
        # 精确的 @ 昵称匹配在应用侧完成
        rules=[{"regex": command_regex(command)}],
        on_offer=handler.handle,
        on_send_result=handler.on_send_result,
    )
    handler.client = client
    return client
