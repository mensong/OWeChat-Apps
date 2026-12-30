# -*- coding: utf-8 -*-
"""会话键归一化与消息渲染。"""

from __future__ import annotations

import re
import unicodedata

_TRAILING_COUNT = re.compile(r"\s*\([0-9]+\)\s*$")
_SPACE = re.compile(r"\s+")


def normalize_chat_key(title: str) -> str:
    """把群标题归一成会话键。

    `测试群聊（2）`、`测试群聊 (2)`、`测试群聊 （2）` 都归一为 `测试群聊`；
    全角字符先做 NFKC，连续空白压成一个空格。
    """

    text = unicodedata.normalize("NFKC", title or "").strip()
    if not text:
        return ""

    normalized = text
    while True:
        stripped = _TRAILING_COUNT.sub("", normalized).strip()
        if stripped == normalized or not stripped:
            break
        normalized = stripped
    return _SPACE.sub(" ", normalized) or text


def render_message(message: dict, for_app_id: str = "") -> str:
    role = message.get("role")
    content = message.get("content") or ""
    sender = message.get("sender") or ""
    app_id = message.get("app_id") or ""
    if not content:
        return ""
    if role == "user":
        return f"{sender}：{content}" if sender else content
    if role == "assistant" and app_id and app_id != for_app_id:
        return f"[机器人:{app_id}] {content}"
    return content


def render_messages(messages: list[dict], for_app_id: str = "") -> list[dict]:
    """渲染成模型消息；连续的多人发言合并成一段 user 消息。"""

    rendered: list[dict] = []
    for message in messages:
        line = render_message(message, for_app_id)
        if not line:
            continue
        role = message.get("role") or "user"
        if role == "user" and rendered and rendered[-1]["role"] == "user":
            rendered[-1]["content"] += "\n" + line
        else:
            rendered.append({"role": role, "content": line})
    return rendered
