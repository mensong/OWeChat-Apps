# -*- coding: utf-8 -*-
"""Web 管理界面 API 测试。"""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from reminder.store import ReminderStore
from reminder.web import WEB_SENDER, WebServer


@pytest.fixture()
def web(tmp_path: Path) -> Iterator[tuple[ReminderStore, str]]:
    store = ReminderStore(tmp_path / "reminders.json")
    server = WebServer(store, host="127.0.0.1", port=0, min_cron_interval_minutes=15)
    server.start()
    try:
        yield store, f"http://127.0.0.1:{server.port}"
    finally:
        server.stop()


def request(base: str, method: str, path: str, payload: Any = None) -> tuple[int, Any]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = Request(
        base + path,
        data=data,
        method=method,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urlopen(req, timeout=5) as resp:
            raw = resp.read().decode("utf-8")
            status = resp.status
    except HTTPError as exc:
        raw = exc.read().decode("utf-8")
        status = exc.code
    try:
        return status, json.loads(raw)
    except json.JSONDecodeError:
        return status, raw


def test_index_page(web: tuple[ReminderStore, str]) -> None:
    _, base = web
    status, body = request(base, "GET", "/")
    assert status == 200
    assert "定时提醒管理" in body


def test_list_empty(web: tuple[ReminderStore, str]) -> None:
    _, base = web
    status, body = request(base, "GET", "/api/reminders")
    assert status == 200
    assert body == {"ok": True, "reminders": []}


def test_create_once_reminder(web: tuple[ReminderStore, str]) -> None:
    store, base = web
    status, body = request(
        base,
        "POST",
        "/api/reminders",
        {"trigger": "2099-01-01 12:30", "chat_title": "测试群", "message": "喝水"},
    )
    assert status == 201
    reminder = body["reminder"]
    assert reminder["sender"] == WEB_SENDER
    assert reminder["chat_title"] == "测试群"
    assert reminder["trigger_dt"] == "2099-01-01T12:30:00"
    assert reminder["next_dt"] == "2099-01-01T12:30:00"
    assert len(store.snapshot()) == 1


def test_create_strips_group_count_from_chat_title(
    web: tuple[ReminderStore, str],
) -> None:
    store, base = web
    status, body = request(
        base,
        "POST",
        "/api/reminders",
        {"trigger": "2099-01-01 12:30", "chat_title": "测试群（71）", "message": "喝水"},
    )
    assert status == 201
    assert body["reminder"]["chat_title"] == "测试群"
    assert store.get(body["reminder"]["id"]).chat_title == "测试群"  # type: ignore[union-attr]


def test_create_requires_chat_title(web: tuple[ReminderStore, str]) -> None:
    store, base = web
    status, body = request(
        base,
        "POST",
        "/api/reminders",
        {"trigger": "2099-01-01 12:30", "message": "喝水"},
    )
    assert status == 400
    assert "会话名" in body["error"]
    assert store.snapshot() == []


def test_create_cron_reminder(web: tuple[ReminderStore, str]) -> None:
    _, base = web
    status, body = request(
        base,
        "POST",
        "/api/reminders",
        {"trigger": "0.23.*.*.*", "chat_title": "测试群", "message": "打竞技场"},
    )
    assert status == 201
    reminder = body["reminder"]
    assert reminder["trigger_time"] == "0 23 * * *"
    assert reminder["is_cron"] is True
    assert reminder["next_dt"] is not None


def test_create_rejects_short_cron(web: tuple[ReminderStore, str]) -> None:
    store, base = web
    status, body = request(
        base,
        "POST",
        "/api/reminders",
        {"trigger": "*/5.*.*.*.*", "chat_title": "测试群"},
    )
    assert status == 400
    assert "15 分钟" in body["error"]
    assert store.snapshot() == []


def test_create_rejects_invalid_trigger(web: tuple[ReminderStore, str]) -> None:
    store, base = web
    status, body = request(
        base,
        "POST",
        "/api/reminders",
        {"trigger": "abc", "chat_title": "测试群"},
    )
    assert status == 400
    assert "格式不正确" in body["error"]
    assert store.snapshot() == []


def test_create_rejects_bad_json(web: tuple[ReminderStore, str]) -> None:
    _, base = web
    req = Request(base + "/api/reminders", data=b"not json", method="POST")
    with pytest.raises(HTTPError) as excinfo:
        urlopen(req, timeout=5)
    assert excinfo.value.code == 400


def test_delete_reminder(web: tuple[ReminderStore, str]) -> None:
    store, base = web
    _, body = request(
        base,
        "POST",
        "/api/reminders",
        {"trigger": "0.23.*.*.*", "chat_title": "测试群", "message": "x"},
    )
    reminder_id = body["reminder"]["id"]

    status, _ = request(base, "DELETE", f"/api/reminders/{reminder_id}")
    assert status == 200
    assert store.snapshot() == []

    status, _ = request(base, "DELETE", f"/api/reminders/{reminder_id}")
    assert status == 404


def test_cron_preview(web: tuple[ReminderStore, str]) -> None:
    _, base = web
    status, body = request(base, "POST", "/api/cron/preview", {"expr": "0.23.*.*.*"})
    assert status == 200
    assert body["canonical"] == "0 23 * * *"
    assert body["min_interval_minutes"] == 1440
    assert len(body["next"]) == 3
    assert body["next"][0].endswith("23:00:00")


def test_cron_preview_rejects_short_interval(web: tuple[ReminderStore, str]) -> None:
    _, base = web
    status, body = request(base, "POST", "/api/cron/preview", {"expr": "*/5.*.*.*.*"})
    assert status == 400
    assert "15 分钟" in body["error"]


def test_cron_preview_invalid(web: tuple[ReminderStore, str]) -> None:
    _, base = web
    status, _ = request(base, "POST", "/api/cron/preview", {"expr": "abc"})
    assert status == 400


def test_unknown_path(web: tuple[ReminderStore, str]) -> None:
    _, base = web
    status, _ = request(base, "GET", "/nope")
    assert status == 404
