# -*- coding: utf-8 -*-
"""时间解析单元测试。"""

from datetime import datetime, timedelta

import pytest
from freezegun import freeze_time

from reminder.time_parser import advance_cron, cron_min_interval, is_cron, make_cron, parse_once


@freeze_time("2026-11-18 09:00:00")
def test_only_time_parsed_as_today() -> None:
    assert parse_once("12:30") == datetime(2026, 11, 18, 12, 30)


@freeze_time("2026-11-18 13:00:00")
def test_only_time_passed_rolls_to_tomorrow() -> None:
    assert parse_once("12:30") == datetime(2026, 11, 19, 12, 30)


@freeze_time("2026-11-18 09:00:00")
def test_explicit_datetime() -> None:
    assert parse_once("2026-11-18 12:30") == datetime(2026, 11, 18, 12, 30)


@freeze_time("2026-11-18 09:00:00")
def test_explicit_past_datetime_returns_none() -> None:
    assert parse_once("2026-11-17 12:30") is None


@freeze_time("2026-11-18 09:00:00")
def test_tomorrow_prefix() -> None:
    assert parse_once("明天12:30") == datetime(2026, 11, 19, 12, 30)


@freeze_time("2026-11-18 09:00:00")
def test_day_after_tomorrow_prefix() -> None:
    assert parse_once("后天 8:00") == datetime(2026, 11, 20, 8, 0)


@freeze_time("2026-11-18 09:00:00")
def test_today_prefix() -> None:
    assert parse_once("今天12:30") == datetime(2026, 11, 18, 12, 30)


@freeze_time("2026-11-18 00:01:00")
def test_late_time_still_today() -> None:
    assert parse_once("23:59") == datetime(2026, 11, 18, 23, 59)


@freeze_time("2026-11-18 23:59:30")
def test_late_time_passed_rolls_to_tomorrow() -> None:
    assert parse_once("23:59") == datetime(2026, 11, 19, 23, 59)


def test_invalid_text_returns_none() -> None:
    assert parse_once("abc") is None


@freeze_time("2026-11-18 09:00:00")
def test_duration_hours() -> None:
    assert parse_once("6小时后") == datetime(2026, 11, 18, 15, 0)


@freeze_time("2026-11-18 09:00:00")
def test_duration_suffix_variants() -> None:
    assert parse_once("30分钟之后") == datetime(2026, 11, 18, 9, 30)
    assert parse_once("2个星期以后") == datetime(2026, 12, 2, 9, 0)


@freeze_time("2026-11-18 09:00:00")
def test_duration_combined_units() -> None:
    assert parse_once("7小时38分钟后") == datetime(2026, 11, 18, 16, 38)


@freeze_time("2026-11-18 09:00:00")
def test_duration_half() -> None:
    assert parse_once("半小时后") == datetime(2026, 11, 18, 9, 30)
    assert parse_once("半个钟头后") == datetime(2026, 11, 18, 9, 30)


@freeze_time("2026-11-18 23:00:00")
def test_duration_cross_day() -> None:
    assert parse_once("6小时后") == datetime(2026, 11, 19, 5, 0)


@freeze_time("2026-11-18 09:00:00")
def test_duration_requires_suffix_and_positive() -> None:
    assert parse_once("6小时") is None
    assert parse_once("0分钟后") is None


@freeze_time("2026-11-18 09:00:00")
def test_chinese_hour() -> None:
    assert parse_once("12点") == datetime(2026, 11, 18, 12, 0)
    assert parse_once("15点") == datetime(2026, 11, 18, 15, 0)


@freeze_time("2026-11-18 09:00:00")
def test_chinese_hour_minutes() -> None:
    assert parse_once("12点半") == datetime(2026, 11, 18, 12, 30)
    assert parse_once("12点05分") == datetime(2026, 11, 18, 12, 5)
    assert parse_once("12点整") == datetime(2026, 11, 18, 12, 0)
    assert parse_once("12点钟") == datetime(2026, 11, 18, 12, 0)


@freeze_time("2026-11-18 09:00:00")
def test_chinese_hour_with_relative_day() -> None:
    assert parse_once("明天8点") == datetime(2026, 11, 19, 8, 0)


@freeze_time("2026-11-18 13:00:00")
def test_chinese_hour_passed_rolls_to_tomorrow() -> None:
    assert parse_once("12点") == datetime(2026, 11, 19, 12, 0)


@freeze_time("2026-11-18 09:00:00")
def test_invalid_chinese_hour_returns_none() -> None:
    assert parse_once("25点") is None


@pytest.mark.parametrize(
    "expr",
    ["30 12 * * *", "*/5 * * * *", "0 9 * * 1-5", "0 0 1 * *", "*/5 * * * * *"],
)
def test_is_cron_true(expr: str) -> None:
    assert is_cron(expr) is True


@pytest.mark.parametrize("expr", ["abc", "1 2 3", "12:30", "", "* * * * * * *"])
def test_is_cron_false(expr: str) -> None:
    assert is_cron(expr) is False


def test_advance_cron_skips_backlog() -> None:
    last = advance_cron(
        "*/1 * * * *", datetime(2026, 11, 17, 9, 0), datetime(2026, 11, 18, 9, 2, 30)
    )
    assert last == datetime(2026, 11, 18, 9, 2)


def test_cron_min_interval_minutes() -> None:
    assert cron_min_interval("*/5 * * * *") == timedelta(minutes=5)
    assert cron_min_interval("*/15 * * * *") == timedelta(minutes=15)


def test_cron_min_interval_weekdays() -> None:
    assert cron_min_interval("0 9 * * 1-5") == timedelta(days=1)


def test_six_field_cron_seconds_first() -> None:
    assert cron_min_interval("0 0 9 * * *") == timedelta(days=1)


def test_make_cron_six_field_next_occurrence() -> None:
    cron = make_cron("0 0 9 * * *", datetime(2026, 11, 18, 10, 0))
    assert cron.get_next(datetime) == datetime(2026, 11, 19, 9, 0)


def test_cron_min_interval_rejects_per_second() -> None:
    assert cron_min_interval("*/1 * * * * *") == timedelta(seconds=1)
