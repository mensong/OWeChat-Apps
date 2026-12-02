# -*- coding: utf-8 -*-
"""提醒存储单元测试。"""

import json
from pathlib import Path

import pytest

from reminder import store as store_module
from reminder.models import Reminder
from reminder.store import ReminderStore


def make_reminder(rid: str = "r1", **overrides: object) -> Reminder:
    data: dict[str, object] = {
        "id": rid,
        "trigger_time": "12:30",
        "is_cron": False,
        "sender": "张三",
        "message": "喝水",
        "dispatch_id": "d1",
        "created_at": "2026-11-18T09:00:00",
        "trigger_dt": "2026-11-18T12:30:00",
        "last_fired": None,
    }
    data.update(overrides)
    return Reminder(**data)  # type: ignore[arg-type]


def test_add_get_snapshot(tmp_path: Path) -> None:
    store = ReminderStore(tmp_path / "data" / "reminders.json")
    assert store.snapshot() == []

    store.add(make_reminder())

    fetched = store.get("r1")
    assert fetched is not None
    assert fetched.sender == "张三"
    assert [r.id for r in store.snapshot()] == ["r1"]


def test_update_and_remove(tmp_path: Path) -> None:
    store = ReminderStore(tmp_path / "reminders.json")
    store.add(make_reminder())

    updated = make_reminder()
    updated.last_fired = "2026-11-18T12:30:00"
    store.update(updated)
    assert store.get("r1").last_fired == "2026-11-18T12:30:00"  # type: ignore[union-attr]

    store.remove("r1")
    assert store.snapshot() == []
    store.remove("missing")


def test_update_missing_raises(tmp_path: Path) -> None:
    store = ReminderStore(tmp_path / "reminders.json")
    with pytest.raises(KeyError):
        store.update(make_reminder())


def test_snapshot_returns_copies(tmp_path: Path) -> None:
    store = ReminderStore(tmp_path / "reminders.json")
    store.add(make_reminder())
    copy = store.snapshot()[0]
    copy.message = "被改掉了"
    assert store.get("r1").message == "喝水"  # type: ignore[union-attr]


def test_reload_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "reminders.json"
    store = ReminderStore(path)
    store.add(make_reminder())
    store.add(make_reminder("r2", trigger_time="*/5 * * * *", is_cron=True, trigger_dt=None))

    reloaded = ReminderStore(path)
    snapshot = sorted(reloaded.snapshot(), key=lambda r: r.id)
    assert [r.id for r in snapshot] == ["r1", "r2"]
    assert snapshot[1].is_cron is True
    assert snapshot[1].trigger_dt is None

    raw = json.loads(path.read_text(encoding="utf-8"))
    assert len(raw) == 2
    assert raw[0]["message"] == "喝水"


def test_chat_fields_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "reminders.json"
    store = ReminderStore(path)
    store.add(make_reminder(chat_title="测试群", chat_type="group"))

    reloaded = ReminderStore(path).get("r1")
    assert reloaded is not None
    assert reloaded.chat_title == "测试群"
    assert reloaded.chat_type == "group"


def test_legacy_entry_without_chat_fields(tmp_path: Path) -> None:
    path = tmp_path / "reminders.json"
    path.write_text(
        json.dumps(
            [
                {
                    "id": "r1",
                    "trigger_time": "12:30",
                    "is_cron": False,
                    "sender": "张三",
                    "message": "喝水",
                    "dispatch_id": "d1",
                    "created_at": "2026-11-18T09:00:00",
                    "trigger_dt": "2026-11-18T12:30:00",
                    "last_fired": None,
                }
            ]
        ),
        encoding="utf-8",
    )
    reminder = ReminderStore(path).get("r1")
    assert reminder is not None
    assert reminder.chat_title == ""
    assert reminder.matches_chat("任意群", "group") is False


def test_load_strips_group_count_from_chat_title(tmp_path: Path) -> None:
    path = tmp_path / "reminders.json"
    path.write_text(
        json.dumps(
            [
                {
                    "id": "r1",
                    "trigger_time": "12:30",
                    "is_cron": False,
                    "sender": "张三",
                    "message": "喝水",
                    "dispatch_id": "d1",
                    "created_at": "2026-11-18T09:00:00",
                    "trigger_dt": "2026-11-18T12:30:00",
                    "last_fired": None,
                    "chat_title": "888种田大队（71）",
                    "chat_type": "group",
                }
            ]
        ),
        encoding="utf-8",
    )
    reminder = ReminderStore(path).get("r1")
    assert reminder is not None
    assert reminder.chat_title == "888种田大队"
    assert reminder.matches_chat("888种田大队", "group") is True


def test_corrupt_file_starts_empty(tmp_path: Path) -> None:
    path = tmp_path / "reminders.json"
    path.write_text("{not json", encoding="utf-8")
    store = ReminderStore(path)
    assert store.snapshot() == []


def test_corrupt_entry_starts_empty(tmp_path: Path) -> None:
    path = tmp_path / "reminders.json"
    path.write_text('[{"id": "r1"}]', encoding="utf-8")
    store = ReminderStore(path)
    assert store.snapshot() == []


def test_missing_file_starts_empty(tmp_path: Path) -> None:
    store = ReminderStore(tmp_path / "nested" / "reminders.json")
    assert store.snapshot() == []


def test_atomic_write_failure_keeps_original(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "reminders.json"
    store = ReminderStore(path)
    store.add(make_reminder())
    original = path.read_text(encoding="utf-8")

    def boom(src: str, dst: str) -> None:
        raise OSError("replace failed")

    monkeypatch.setattr(store_module.os, "replace", boom)
    with pytest.raises(OSError):
        store.add(make_reminder("r2"))

    assert path.read_text(encoding="utf-8") == original
    assert [r.id for r in store.snapshot()] == ["r1"]
    assert not path.with_name("reminders.json.tmp").exists()
