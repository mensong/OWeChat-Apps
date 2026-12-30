# -*- coding: utf-8 -*-
"""parse_recall 的 OCR 变体专项测试。"""

import pytest

from anti_recall.parser import BLANK_CHARS, QUOTE_CHARS, parse_recall


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("“是你的益达”撤回了一条消息", "是你的益达"),
        ('"是你的益达"撤回了一条消息', "是你的益达"),
        ("‘是你的益达’撤回了一条消息", "是你的益达"),
        ("'是你的益达'撤回了一条消息", "是你的益达"),
        ("是你的益达撤回了一条消息", "是你的益达"),
        ("“ 是你的益达 ”撤回了一条消息", "是你的益达"),
        ("“是你的益达” 撤回了一条消息", "是你的益达"),
        ("“是你的益达”撤回了一条 消息", "是你的益达"),
        ("“是你的益达”撤回了消息", "是你的益达"),
        ("“是你的益达”撤回1条消息", "是你的益达"),
        ("撤回了一条消息", None),
        ("今天天气不错", None),
        ("", None),
        ("“”撤回了一条消息", None),
    ],
)
def test_parse_recall(content, expected):
    assert parse_recall(content) == expected


def test_quote_chars_exact():
    assert set(QUOTE_CHARS) == {'"', "'", "“", "”", "‘", "’"}
    assert len(QUOTE_CHARS) == 6


def test_blank_chars_covers_ocr_whitespace():
    for ch in (" ", "\t", "　", " ", "​", "﻿"):
        assert ch in BLANK_CHARS
