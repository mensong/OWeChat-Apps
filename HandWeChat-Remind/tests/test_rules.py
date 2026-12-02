# -*- coding: utf-8 -*-
"""网关规则生成：与 OfferHandler 入口条件保持一致的匹配测试。"""

import re

import pytest

from reminder.rules import build_rules

BOT = "机器人名字"


def matched(content: str, rules: list[dict] | None = None) -> bool:
    if rules is None:
        rules = build_rules(BOT)
    # 网关按原始内容做 re.search，且只匹配前 2000 字符
    return re.compile(rules[0]["regex"]).search(content[:2000]) is not None


@pytest.mark.parametrize(
    "content",
    [
        f"@{BOT}12:30提醒我喝水",
        f"＠{BOT}12:30提醒我喝水",
        "@ 机 器 人 名 字 18：00 提 醒 我 吃饭",
        f"提醒我 12:30喝水 @{BOT}",
        f"@{BOT} 提醒我12:30喝水",
        "＠ 机 器 人 名 字 提　醒　我",  # 全角空格
        f"@{BOT}我的提醒",
        "@ 机 器 人 名 字 我 的 提 醒",
    ],
)
def test_rule_matches_ocr_variants(content: str) -> None:
    assert matched(content)


@pytest.mark.parametrize(
    "content",
    [
        "今天天气不错",
        "@别人12:30提醒我喝水",
        f"@{BOT}12:30喝水",
        "提醒我 12:30喝水",
        "提醒机器人名字要喝水",
        "我的提醒",
        "@别人我的提醒",
    ],
)
def test_rule_ignores_unrelated_messages(content: str) -> None:
    assert not matched(content)


def test_rule_escapes_bot_name_regex_chars() -> None:
    rules = build_rules("Bot++")
    assert matched("@Bot++12:30提醒我喝水", rules)
    assert not matched("@Bot12:30提醒我喝水", rules)


def test_default_rule_within_gateway_limit() -> None:
    assert len(build_rules(BOT)[0]["regex"]) <= 200
