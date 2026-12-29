# -*- coding: utf-8 -*-
"""offer 处理单元测试。"""

import time
from datetime import datetime
from pathlib import Path

import pytest
from freezegun import freeze_time
from handwechat_gateway_sdk import Decision, Offer, ResponseItem

from reminder.handler import (
    BAD_TIME_REPLY,
    CRON_INTERVAL_REPLY,
    EMPTY_TIME_REPLY,
    LIST_MAX_ITEMS,
    MAX_RESPONSE_TEXT,
    UNKNOWN_CHAT_REPLY,
    OfferHandler,
    build_list_reply,
)
from reminder.models import Reminder
from reminder.store import ReminderStore

BOT = "机器人名字"
CHAT = ("测试群", "group")


@pytest.fixture()
def store(tmp_path: Path) -> ReminderStore:
    return ReminderStore(tmp_path / "reminders.json")


@pytest.fixture()
def handler(store: ReminderStore) -> OfferHandler:
    return OfferHandler(BOT, store, chat_provider=lambda: CHAT)


def make_offer(
    content: str,
    sender: str = "张三",
    dispatch_id: str = "d1",
    response: tuple[ResponseItem, ...] = (),
) -> Offer:
    return Offer(
        offer_id="o1",
        dispatch_id=dispatch_id,
        pinned=False,
        deadline_ms=800,
        pin=None,
        content=content,
        sender=sender,
        message={"id": "128", "sender": sender, "content": content},
        response=response,
    )


def reply_text(decision: Decision) -> str:
    assert decision.action == "consume"
    assert decision.response is not None
    return decision.response[-1].text or ""


def test_non_matching_message_rewrites(handler: OfferHandler, store: ReminderStore) -> None:
    decision = handler.handle(make_offer("今天天气不错"))
    assert decision.action == "rewrite"
    assert decision.response is None
    assert store.snapshot() == []


def test_other_bot_mention_rewrites(handler: OfferHandler) -> None:
    assert handler.handle(make_offer("@别的机器人12:30提醒我喝水")).action == "rewrite"


def test_consume_keeps_existing_response(handler: OfferHandler) -> None:
    existing = ResponseItem(id="r-1", app="fixer", text="已识别：签到")
    decision = handler.handle(
        make_offer(f"@{BOT}提醒我喝水", response=(existing,))
    )
    assert decision.action == "consume"
    assert decision.response is not None
    assert [item.id for item in decision.response] == ["r-1", ""]
    assert decision.response[0].text is None
    assert decision.response[1].text == EMPTY_TIME_REPLY


@freeze_time("2026-11-18 09:00:00")
def test_long_list_reply_clipped(handler: OfferHandler, store: ReminderStore) -> None:
    for index in range(LIST_MAX_ITEMS):
        store.add(
            Reminder(
                id=str(index),
                trigger_time="12:30",
                is_cron=False,
                sender="张三",
                message="长" * 200,
                dispatch_id="d1",
                created_at="2026-11-18T08:00:00",
                trigger_dt=f"2026-11-18T12:{index:02d}:00",
                last_fired=None,
            )
        )
    decision = handler.handle(make_offer(f"@{BOT}我的提醒"))
    text = reply_text(decision)
    assert len(text) == MAX_RESPONSE_TEXT
    assert text.endswith("…")


@freeze_time("2026-11-18 09:00:00")
def test_register_once_reminder(handler: OfferHandler, store: ReminderStore) -> None:
    decision = handler.handle(make_offer(f"@{BOT}12:30提醒我喝水"))
    assert decision.action == "consume"
    assert reply_text(decision) == "[@张三] 好的，我会在 2026-11-18 12:30 提醒你。"

    reminders = store.snapshot()
    assert len(reminders) == 1
    assert reminders[0].message == "喝水"
    assert reminders[0].is_cron is False
    assert reminders[0].trigger_dt == "2026-11-18T12:30:00"
    assert reminders[0].dispatch_id == "d1"
    assert reminders[0].sender == "张三"


@freeze_time("2026-11-18 09:00:00")
def test_register_without_message(handler: OfferHandler, store: ReminderStore) -> None:
    decision = handler.handle(make_offer(f"@{BOT}12:30提醒我"))
    assert decision.action == "consume"
    assert store.snapshot()[0].message == ""


def test_missing_trigger_time(handler: OfferHandler, store: ReminderStore) -> None:
    decision = handler.handle(make_offer(f"@{BOT}提醒我喝水"))
    assert decision.action == "consume"
    assert reply_text(decision) == EMPTY_TIME_REPLY
    assert store.snapshot() == []


@freeze_time("2026-11-18 09:00:00")
def test_tomorrow_trigger(handler: OfferHandler, store: ReminderStore) -> None:
    decision = handler.handle(make_offer(f"@{BOT}明天12:30提醒我开会"))
    assert decision.action == "consume"
    reminder = store.snapshot()[0]
    assert reminder.trigger_dt == "2026-11-19T12:30:00"


@freeze_time("2026-11-18 09:00:00")
def test_relative_duration_trigger(
    handler: OfferHandler, store: ReminderStore
) -> None:
    decision = handler.handle(make_offer(f"@{BOT}6小时后提醒我扬帆起航啦"))
    assert decision.action == "consume"
    assert reply_text(decision) == "[@张三] 好的，我会在 2026-11-18 15:00 提醒你。"
    reminder = store.snapshot()[0]
    assert reminder.message == "扬帆起航啦"
    assert reminder.trigger_dt == "2026-11-18T15:00:00"


@freeze_time("2026-11-18 09:00:00")
def test_relative_duration_after_keyword(
    handler: OfferHandler, store: ReminderStore
) -> None:
    handler.handle(make_offer(f"@{BOT}提醒我7小时38分钟后收船"))
    reminder = store.snapshot()[0]
    assert reminder.message == "收船"
    assert reminder.trigger_dt == "2026-11-18T16:38:00"


@freeze_time("2026-11-18 09:00:00")
def test_relative_duration_after_message(
    handler: OfferHandler, store: ReminderStore
) -> None:
    handler.handle(make_offer(f"@{BOT}等我半小时后提醒我喝水"))
    reminder = store.snapshot()[0]
    assert reminder.message == "等我 喝水"
    assert reminder.trigger_dt == "2026-11-18T09:30:00"


@freeze_time("2026-11-18 09:00:00")
def test_chinese_hour_trigger(handler: OfferHandler, store: ReminderStore) -> None:
    decision = handler.handle(make_offer(f"@{BOT}12点提醒我打遗迹"))
    assert decision.action == "consume"
    assert reply_text(decision) == "[@张三] 好的，我会在 2026-11-18 12:00 提醒你。"
    reminder = store.snapshot()[0]
    assert reminder.message == "打遗迹"
    assert reminder.trigger_dt == "2026-11-18T12:00:00"


@freeze_time("2026-11-18 09:00:00")
def test_chinese_hour_after_keyword(
    handler: OfferHandler, store: ReminderStore
) -> None:
    handler.handle(make_offer(f"@{BOT}提醒我12点半喝水"))
    reminder = store.snapshot()[0]
    assert reminder.message == "喝水"
    assert reminder.trigger_dt == "2026-11-18T12:30:00"


@freeze_time("2026-11-18 09:00:00")
def test_chinese_hour_after_message(
    handler: OfferHandler, store: ReminderStore
) -> None:
    handler.handle(make_offer(f"@{BOT}等我12点提醒我喝水"))
    reminder = store.snapshot()[0]
    assert reminder.message == "等我 喝水"
    assert reminder.trigger_dt == "2026-11-18T12:00:00"


def test_register_cron(handler: OfferHandler, store: ReminderStore) -> None:
    decision = handler.handle(make_offer(f"@{BOT}30 12 * * *提醒我喝水"))
    assert decision.action == "consume"
    assert reply_text(decision) == "[@张三] 好的，我会按 cron 表达式 30 12 * * * 提醒你。"
    reminder = store.snapshot()[0]
    assert reminder.is_cron is True
    assert reminder.trigger_dt is None
    assert reminder.last_fired is None


def test_bad_trigger_time(handler: OfferHandler, store: ReminderStore) -> None:
    decision = handler.handle(make_offer(f"@{BOT}abc提醒我"))
    assert decision.action == "consume"
    assert reply_text(decision) == BAD_TIME_REPLY
    assert store.snapshot() == []


@freeze_time("2026-11-18 09:00:00")
def test_handle_is_fast(handler: OfferHandler) -> None:
    start = time.perf_counter()
    handler.handle(make_offer(f"@{BOT}12:30提醒我喝水"))
    elapsed = time.perf_counter() - start
    assert elapsed < 0.05


@freeze_time("2026-11-18 09:00:00")
def test_message_keeps_inner_spaces(handler: OfferHandler, store: ReminderStore) -> None:
    handler.handle(make_offer(f"@{BOT} 明天 12:30 提醒我 一起 吃饭 "))
    reminder = store.snapshot()[0]
    assert reminder.message == "一起 吃饭"
    assert reminder.trigger_dt == datetime(2026, 11, 19, 12, 30).isoformat()


def test_store_failure_returns_friendly_reply(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = ReminderStore(tmp_path / "reminders.json")

    def boom(reminder: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(store, "add", boom)
    handler = OfferHandler(BOT, store, chat_provider=lambda: CHAT)
    decision = handler.handle(make_offer(f"@{BOT}12:30提醒我喝水"))
    assert decision.action == "consume"
    assert reply_text(decision) == "登记失败，请稍后再试。"


@freeze_time("2026-11-18 09:00:00")
def test_fullwidth_colon_and_ocr_spaces(handler: OfferHandler, store: ReminderStore) -> None:
    decision = handler.handle(make_offer(f"@ {BOT} 18：00 提 醒 我 吃饭"))
    assert decision.action == "consume"
    assert reply_text(decision) == "[@张三] 好的，我会在 2026-11-18 18:00 提醒你。"
    reminder = store.snapshot()[0]
    assert reminder.trigger_dt == "2026-11-18T18:00:00"
    assert reminder.message == "吃饭"


@freeze_time("2026-11-18 09:00:00")
def test_spaces_inside_bot_name(handler: OfferHandler, store: ReminderStore) -> None:
    spaced_bot = " ".join(BOT)
    decision = handler.handle(make_offer(f"@{spaced_bot} 18:00 提醒我 吃饭"))
    assert decision.action == "consume"
    assert store.snapshot()[0].trigger_dt == "2026-11-18T18:00:00"


@freeze_time("2026-11-18 09:00:00")
def test_spaced_bot_name_missing_time(handler: OfferHandler, store: ReminderStore) -> None:
    spaced_bot = " ".join(BOT)
    decision = handler.handle(make_offer(f"@{spaced_bot} 提醒我喝水"))
    assert reply_text(decision) == EMPTY_TIME_REPLY
    assert store.snapshot() == []


@freeze_time("2026-11-18 09:00:00")
def test_fullwidth_at_and_digits(handler: OfferHandler, store: ReminderStore) -> None:
    handler.handle(make_offer(f"＠{BOT}１８：００提醒我吃饭"))
    assert store.snapshot()[0].trigger_dt == "2026-11-18T18:00:00"


@freeze_time("2026-11-18 09:00:00")
def test_ideographic_full_stop_clock(handler: OfferHandler, store: ReminderStore) -> None:
    handler.handle(make_offer(f"@{BOT}18。00提醒我吃饭"))
    assert store.snapshot()[0].trigger_dt == "2026-11-18T18:00:00"


@freeze_time("2026-11-18 09:00:00")
def test_dotted_clock_is_not_midnight(handler: OfferHandler, store: ReminderStore) -> None:
    handler.handle(make_offer(f"@{BOT}18.00提醒我吃饭"))
    assert store.snapshot()[0].trigger_dt == "2026-11-18T18:00:00"


@freeze_time("2026-11-18 09:00:00")
def test_dotted_date_registers(handler: OfferHandler, store: ReminderStore) -> None:
    handler.handle(make_offer(f"@{BOT}2026.11.18 12:30提醒我开会"))
    assert store.snapshot()[0].trigger_dt == "2026-11-18T12:30:00"


@freeze_time("2026-11-18 09:00:00")
def test_date_with_dotted_clock_rejected(
    handler: OfferHandler, store: ReminderStore
) -> None:
    decision = handler.handle(make_offer(f"@{BOT}2026-11-18 12.30提醒我开会"))
    assert reply_text(decision) == BAD_TIME_REPLY
    assert store.snapshot() == []


def test_dot_separated_cron(handler: OfferHandler, store: ReminderStore) -> None:
    decision = handler.handle(make_offer(f"@{BOT}30.12.*.*.*提醒我喝水"))
    assert reply_text(decision) == "[@张三] 好的，我会按 cron 表达式 30 12 * * * 提醒你。"
    reminder = store.snapshot()[0]
    assert reminder.is_cron is True
    assert reminder.trigger_time == "30 12 * * *"


def test_dot_separated_cron_keeps_ranges(
    handler: OfferHandler, store: ReminderStore
) -> None:
    handler.handle(make_offer(f"@{BOT}0.9.*.*.1-5提醒我喝水"))
    assert store.snapshot()[0].trigger_time == "0 9 * * 1-5"


def test_ideographic_full_stop_as_cron_separator(
    handler: OfferHandler, store: ReminderStore
) -> None:
    handler.handle(make_offer(f"@{BOT}30。12。*。*。*提醒我喝水"))
    assert store.snapshot()[0].trigger_time == "30 12 * * *"


@freeze_time("2026-11-18 09:00:00")
def test_fullwidth_digits_cron(handler: OfferHandler, store: ReminderStore) -> None:
    handler.handle(make_offer(f"@{BOT}３０．１２．＊．＊．＊提醒我喝水"))
    assert store.snapshot()[0].trigger_time == "30 12 * * *"


@freeze_time("2026-11-18 09:00:00")
def test_ocr_spaced_body_keeps_spaces(handler: OfferHandler, store: ReminderStore) -> None:
    handler.handle(make_offer(f"@{BOT}18:00提 醒 我 吃 饭"))
    assert store.snapshot()[0].message == "吃 饭"


def test_cron_interval_too_short_rejected(
    handler: OfferHandler, store: ReminderStore
) -> None:
    decision = handler.handle(make_offer(f"@{BOT}*/5 * * * *提醒我喝水"))
    assert decision.action == "consume"
    assert reply_text(decision) == CRON_INTERVAL_REPLY.format(minutes=15)
    assert store.snapshot() == []


def test_cron_interval_at_limit_allowed(
    handler: OfferHandler, store: ReminderStore
) -> None:
    decision = handler.handle(make_offer(f"@{BOT}*/15 * * * *提醒我喝水"))
    assert decision.action == "consume"
    assert store.snapshot()[0].trigger_time == "*/15 * * * *"


def test_seconds_cron_too_frequent_rejected(
    handler: OfferHandler, store: ReminderStore
) -> None:
    handler.handle(make_offer(f"@{BOT}*/30 * * * * *提醒我喝水"))
    assert store.snapshot() == []


def test_seconds_cron_daily_allowed(handler: OfferHandler, store: ReminderStore) -> None:
    handler.handle(make_offer(f"@{BOT}0 0 9 * * *提醒我喝水"))
    provider = store.snapshot()[0]
    assert provider.trigger_time == "0 0 9 * * *"
    assert provider.is_cron is True


def test_custom_min_interval(tmp_path: Path) -> None:
    store = ReminderStore(tmp_path / "reminders.json")
    handler = OfferHandler(
        BOT, store, min_cron_interval_minutes=30, chat_provider=lambda: CHAT
    )

    handler.handle(make_offer(f"@{BOT}*/20 * * * *提醒我喝水"))
    assert store.snapshot() == []

    handler.handle(make_offer(f"@{BOT}*/30 * * * *提醒我喝水"))
    assert len(store.snapshot()) == 1


def test_min_interval_zero_disables_check(tmp_path: Path) -> None:
    store = ReminderStore(tmp_path / "reminders.json")
    handler = OfferHandler(
        BOT, store, min_cron_interval_minutes=0, chat_provider=lambda: CHAT
    )
    handler.handle(make_offer(f"@{BOT}*/1 * * * *提醒我喝水"))
    assert len(store.snapshot()) == 1


def test_impossible_cron_rejected(handler: OfferHandler, store: ReminderStore) -> None:
    decision = handler.handle(make_offer(f"@{BOT}0 0 31 2 *提醒我喝水"))
    assert reply_text(decision) == BAD_TIME_REPLY
    assert store.snapshot() == []


@freeze_time("2026-11-18 09:00:00")
def test_mention_after_keyword(handler: OfferHandler, store: ReminderStore) -> None:
    handler.handle(make_offer(f"12:30提醒我喝水@{BOT}"))
    reminder = store.snapshot()[0]
    assert reminder.trigger_dt == "2026-11-18T12:30:00"
    assert reminder.message == "喝水"


@freeze_time("2026-11-18 09:00:00")
def test_trigger_after_keyword_whole(handler: OfferHandler, store: ReminderStore) -> None:
    handler.handle(make_offer(f"@{BOT}喝水提醒我12:30"))
    reminder = store.snapshot()[0]
    assert reminder.trigger_dt == "2026-11-18T12:30:00"
    assert reminder.message == "喝水"


@freeze_time("2026-11-18 09:00:00")
def test_glued_trigger_after_keyword(
    handler: OfferHandler, store: ReminderStore
) -> None:
    handler.handle(make_offer(f"@{BOT}提醒我12:30喝水"))
    reminder = store.snapshot()[0]
    assert reminder.trigger_dt == "2026-11-18T12:30:00"
    assert reminder.message == "喝水"


@freeze_time("2026-11-18 09:00:00")
def test_glued_trigger_before_keyword(
    handler: OfferHandler, store: ReminderStore
) -> None:
    handler.handle(make_offer(f"@{BOT}喝水12:30提醒我"))
    reminder = store.snapshot()[0]
    assert reminder.trigger_dt == "2026-11-18T12:30:00"
    assert reminder.message == "喝水"


@freeze_time("2026-11-18 09:00:00")
def test_glued_trigger_with_separator(
    handler: OfferHandler, store: ReminderStore
) -> None:
    handler.handle(make_offer(f"@{BOT}提醒我12:30，喝水"))
    reminder = store.snapshot()[0]
    assert reminder.trigger_dt == "2026-11-18T12:30:00"
    assert reminder.message == "喝水"


@freeze_time("2026-11-18 09:00:00")
def test_glued_tomorrow_trigger(handler: OfferHandler, store: ReminderStore) -> None:
    handler.handle(make_offer(f"@{BOT}提醒我明天12:30开会"))
    reminder = store.snapshot()[0]
    assert reminder.trigger_dt == "2026-11-19T12:30:00"
    assert reminder.message == "开会"


def test_keyword_without_mention_rewrites(handler: OfferHandler) -> None:
    assert handler.handle(make_offer("12:30提醒我喝水")).action == "rewrite"


def test_mention_without_keyword_rewrites(handler: OfferHandler) -> None:
    assert handler.handle(make_offer(f"@{BOT}12:30喝水")).action == "rewrite"


def test_bare_number_not_misread(handler: OfferHandler, store: ReminderStore) -> None:
    decision = handler.handle(make_offer(f"@{BOT}提醒我30喝水"))
    assert reply_text(decision) == EMPTY_TIME_REPLY
    assert store.snapshot() == []


@freeze_time("2026-11-18 09:00:00")
def test_extra_text_kept_in_message(handler: OfferHandler, store: ReminderStore) -> None:
    handler.handle(make_offer(f"@{BOT}大家好提醒我12:30喝水"))
    reminder = store.snapshot()[0]
    assert reminder.trigger_dt == "2026-11-18T12:30:00"
    assert reminder.message == "大家好 喝水"


@freeze_time("2026-11-18 09:00:00")
def test_both_sides_time_prefers_left(handler: OfferHandler, store: ReminderStore) -> None:
    handler.handle(make_offer(f"@{BOT}12:30提醒我13:30"))
    reminder = store.snapshot()[0]
    assert reminder.trigger_dt == "2026-11-18T12:30:00"
    assert reminder.message == "13:30"


def test_cron_after_keyword_whole(handler: OfferHandler, store: ReminderStore) -> None:
    handler.handle(make_offer(f"@{BOT}喝水提醒我0.23.*.*.*"))
    reminder = store.snapshot()[0]
    assert reminder.is_cron is True
    assert reminder.trigger_time == "0 23 * * *"
    assert reminder.message == "喝水"


def test_glued_cron_last_field_rejected(
    handler: OfferHandler, store: ReminderStore
) -> None:
    decision = handler.handle(make_offer(f"@{BOT}提醒我0.23.*.*.*喝水"))
    assert reply_text(decision) == EMPTY_TIME_REPLY
    assert store.snapshot() == []


@freeze_time("2026-11-18 09:00:00")
def test_my_reminders_empty(handler: OfferHandler) -> None:
    decision = handler.handle(make_offer(f"@{BOT}我的提醒"))
    assert decision.action == "consume"
    assert reply_text(decision) == "[@张三] 你还没有提醒。"


@freeze_time("2026-11-18 09:00:00")
def test_my_reminders_lists_only_sender(
    handler: OfferHandler, store: ReminderStore
) -> None:
    handler.handle(make_offer(f"@{BOT}12:30提醒我喝水", sender="张三"))
    handler.handle(make_offer(f"@{BOT}18:00提醒我开会", sender="张三"))
    handler.handle(make_offer(f"@{BOT}10:00提醒我别人", sender="李四"))
    decision = handler.handle(make_offer(f"@{BOT}我的提醒", sender="张三"))
    assert decision.action == "consume"
    assert reply_text(decision) == (
        "[@张三]的提醒：\n"
        "1. 2026-11-18 12:30 喝水 · 测试群\n"
        "2. 2026-11-18 18:00 开会 · 测试群"
    )


@freeze_time("2026-11-18 09:00:00")
def test_my_reminders_cron_item(handler: OfferHandler) -> None:
    handler.handle(make_offer(f"@{BOT}0.23.*.*.*提醒我打竞技场"))
    decision = handler.handle(make_offer(f"@{BOT}我的提醒"))
    assert reply_text(decision) == "[@张三]的提醒：\n1. cron 0 23 * * * 打竞技场 · 测试群"


@freeze_time("2026-11-18 09:00:00")
def test_my_reminders_sorted_by_next_trigger(handler: OfferHandler) -> None:
    handler.handle(make_offer(f"@{BOT}明天12:30提醒我会"))
    handler.handle(make_offer(f"@{BOT}0.23.*.*.*提醒我打竞技场"))
    decision = handler.handle(make_offer(f"@{BOT}我的提醒"))
    assert reply_text(decision) == (
        "[@张三]的提醒：\n"
        "1. cron 0 23 * * * 打竞技场 · 测试群\n"
        "2. 2026-11-19 12:30 会 · 测试群"
    )


@freeze_time("2026-11-18 09:00:00")
def test_my_reminders_ocr_spaces_and_punctuation(handler: OfferHandler) -> None:
    handler.handle(make_offer(f"@{BOT}12:30提醒我喝水"))
    decision = handler.handle(make_offer(f"@{BOT} 我 的 提 醒。"))
    assert decision.action == "consume"
    assert reply_text(decision) == "[@张三]的提醒：\n1. 2026-11-18 12:30 喝水 · 测试群"


@freeze_time("2026-11-18 09:00:00")
def test_my_reminders_empty_message_item(
    handler: OfferHandler, store: ReminderStore
) -> None:
    handler.handle(make_offer(f"@{BOT}12:30提醒我"))
    decision = handler.handle(make_offer(f"@{BOT}我的提醒"))
    assert reply_text(decision) == "[@张三]的提醒：\n1. 2026-11-18 12:30 · 测试群"


def test_my_reminders_truncated_at_limit() -> None:
    reminders = [
        Reminder(
            id=str(index),
            trigger_time="12:30",
            is_cron=False,
            sender="张三",
            message=f"m{index}",
            dispatch_id="d1",
            created_at=f"2026-11-18T09:{index:02d}:00",
            trigger_dt=f"2026-11-18T12:{index:02d}:00",
            last_fired=None,
        )
        for index in range(LIST_MAX_ITEMS + 1)
    ]
    lines = build_list_reply(reminders, "张三").splitlines()
    assert len(lines) == LIST_MAX_ITEMS + 2
    assert lines[-1] == "…"


def test_my_reminders_item_flattens_newlines() -> None:
    reminder = Reminder(
        id="1",
        trigger_time="12:30",
        is_cron=False,
        sender="张三",
        message="喝水\n开会",
        dispatch_id="d1",
        created_at="2026-11-18T09:00:00",
        trigger_dt="2026-11-18T12:30:00",
        last_fired=None,
    )
    assert build_list_reply([reminder], "张三").splitlines()[-1] == (
        "1. 2026-11-18 12:30 喝水 开会"
    )


@freeze_time("2026-11-18 09:00:00")
def test_register_records_chat_and_list_shows_it(store: ReminderStore) -> None:
    handler = OfferHandler(
        BOT, store, chat_provider=lambda: ("测试群", "group")
    )
    handler.handle(make_offer(f"@{BOT}12:30提醒我喝水"))

    reminder = store.snapshot()[0]
    assert reminder.chat_title == "测试群"
    assert reminder.chat_type == "group"

    decision = handler.handle(make_offer(f"@{BOT}我的提醒"))
    assert reply_text(decision) == (
        "[@张三]的提醒：\n1. 2026-11-18 12:30 喝水 · 测试群"
    )


def test_register_rejected_when_chat_unknown(store: ReminderStore) -> None:
    handler = OfferHandler(BOT, store)
    decision = handler.handle(make_offer(f"@{BOT}12:30提醒我喝水"))
    assert decision.action == "consume"
    assert reply_text(decision) == UNKNOWN_CHAT_REPLY
    assert store.snapshot() == []
