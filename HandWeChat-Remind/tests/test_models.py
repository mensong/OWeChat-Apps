# -*- coding: utf-8 -*-
"""提醒数据模型单元测试。"""

import pytest

from reminder.models import Reminder, strip_group_count


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("888种田大队（71）", "888种田大队"),
        ("888种田大队  （71）", "888种田大队"),
        ("888种田大队(71)", "888种田大队"),
        ("888种田大队 (71)", "888种田大队"),
        ("888种田大队（７１）", "888种田大队"),
        ("888种田大队（2024）", "888种田大队"),
        ("888种田大队", "888种田大队"),
        ("888种田大队（七十一）", "888种田大队（七十一）"),
        ("888种田大队(71)人", "888种田大队(71)人"),
        ("（71）", "（71）"),
        ("", ""),
    ],
)
def test_strip_group_count(title: str, expected: str) -> None:
    assert strip_group_count(title) == expected


def test_from_dict_strips_group_count() -> None:
    reminder = Reminder.from_dict(
        {
            "id": "r1",
            "trigger_time": "12:30",
            "is_cron": False,
            "sender": "张三",
            "created_at": "2026-11-18T09:00:00",
            "chat_title": "888种田大队（71）",
            "chat_type": "group",
        }
    )
    assert reminder.chat_title == "888种田大队"
    assert reminder.matches_chat("888种田大队", "group") is True
