# -*- coding: utf-8 -*-
"""长回复切分。"""

from __future__ import annotations

import re

_SENTENCE_END = re.compile(r"(?<=[。！？!?；;…])")
_BOT_TAG = re.compile(r"^\s*\[机器人[:：][^\]\n]*\]\s*")
_MENTION_TAG = re.compile(r"^\s*\[@[^\]\n]*\]\s*")


def strip_prefix(text: str, prefix: str) -> str:
    """去掉开头重复出现的前缀，如 `AI: AI: 正文` -> `正文`。"""

    text = text or ""
    body = (prefix or "").strip().rstrip(":：").strip()
    if not body:
        return text
    pattern = re.compile(
        r"^\s*" + re.escape(body) + r"\s*[:：]\s*", re.IGNORECASE
    )
    while True:
        stripped = pattern.sub("", text, count=1)
        if stripped == text:
            return text
        text = stripped


def strip_decorations(text: str, prefix: str = "") -> str:
    """去掉模型开场自带的前缀、`[机器人:x]` 标签和 `[@某人]` 标签。"""

    text = (text or "").lstrip()
    while text:
        original = text
        text = strip_prefix(text, prefix).lstrip()
        text = _BOT_TAG.sub("", text, count=1).lstrip()
        text = _MENTION_TAG.sub("", text, count=1).lstrip()
        if text == original:
            break
    return text


def split_reply(text: str, max_chars: int) -> list[str]:
    """按段落、句子、硬切分的顺序把回复拆成不超过 max_chars 的多条。"""

    text = (text or "").strip()
    if not text:
        return []
    if max_chars < 1:
        max_chars = 1
    if len(text) <= max_chars:
        return [text]

    chunks: list[str] = []
    buffer = ""

    for paragraph in text.split("\n"):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        for piece in _paragraph_pieces(paragraph, max_chars):
            if not buffer:
                buffer = piece
            elif len(buffer) + 1 + len(piece) <= max_chars:
                buffer += "\n" + piece
            else:
                chunks.append(buffer)
                buffer = piece

    if buffer:
        chunks.append(buffer)
    return chunks


def _paragraph_pieces(paragraph: str, max_chars: int) -> list[str]:
    if len(paragraph) <= max_chars:
        return [paragraph]

    pieces: list[str] = []
    buffer = ""
    for sentence in _SENTENCE_END.split(paragraph):
        if not sentence:
            continue
        if len(sentence) > max_chars:
            if buffer:
                pieces.append(buffer)
                buffer = ""
            pieces.extend(
                sentence[index : index + max_chars]
                for index in range(0, len(sentence), max_chars)
            )
            continue
        if len(buffer) + len(sentence) <= max_chars:
            buffer += sentence
        else:
            if buffer:
                pieces.append(buffer)
            buffer = sentence
    if buffer:
        pieces.append(buffer)
    return pieces
