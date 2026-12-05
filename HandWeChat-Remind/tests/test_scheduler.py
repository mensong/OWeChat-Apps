# -*- coding: utf-8 -*-
"""调度器单元测试。"""

import asyncio
from pathlib import Path

from freezegun import freeze_time

from reminder.models import Reminder
from reminder.scheduler import Scheduler, build_text
from reminder.store import ReminderStore


class FakeClient:
    def __init__(self, fail_times: int = 0, connected: bool = True) -> None:
        self.connected = connected
        self.fail_times = fail_times
        self.sent: list[tuple[str, str]] = []

    async def send(self, text: str, request_id: str = "", dispatch_id: str = "") -> None:
        if self.fail_times > 0:
            self.fail_times -= 1
            raise RuntimeError("send boom")
        self.sent.append((text, request_id))


CHAT_TITLE = "测试群"
CHAT = (CHAT_TITLE, "group")


def make_scheduler(
    store: ReminderStore,
    client: FakeClient,
    *,
    merge_max_chars: int = 500,
) -> Scheduler:
    return Scheduler(
        store,
        client,
        merge_max_chars=merge_max_chars,
        chat_provider=lambda: CHAT,
    )


def make_once(
    rid: str = "r1",
    trigger_dt: str = "2026-11-18T12:30:00",
    message: str = "喝水",
    sender: str = "张三",
    chat_title: str = CHAT_TITLE,
    chat_type: str | None = "group",
) -> Reminder:
    return Reminder(
        id=rid,
        trigger_time="12:30",
        is_cron=False,
        sender=sender,
        message=message,
        dispatch_id="d1",
        created_at="2026-11-18T09:00:00",
        trigger_dt=trigger_dt,
        last_fired=None,
        chat_title=chat_title,
        chat_type=chat_type,
    )


def make_cron(
    rid: str = "c1",
    expr: str = "*/1 * * * *",
    created_at: str = "2026-11-18T09:00:00",
    last_fired: str | None = None,
    chat_title: str = CHAT_TITLE,
    chat_type: str | None = "group",
) -> Reminder:
    return Reminder(
        id=rid,
        trigger_time=expr,
        is_cron=True,
        sender="张三",
        message="喝水",
        dispatch_id="d1",
        created_at=created_at,
        trigger_dt=None,
        last_fired=last_fired,
        chat_title=chat_title,
        chat_type=chat_type,
    )


def build_store(tmp_path: Path, *reminders: Reminder) -> ReminderStore:
    store = ReminderStore(tmp_path / "reminders.json")
    for reminder in reminders:
        store.add(reminder)
    return store


def tick(scheduler: Scheduler) -> None:
    asyncio.run(scheduler._tick())


@freeze_time("2026-11-18 12:30:10")
def test_once_fires_and_is_removed(tmp_path: Path) -> None:
    store = build_store(tmp_path, make_once())
    client = FakeClient()
    tick(make_scheduler(store, client))

    assert len(client.sent) == 1
    text, request_id = client.sent[0]
    assert text == "[@张三] 喝水"
    assert request_id
    assert store.snapshot() == []


@freeze_time("2026-11-18 12:30:10")
def test_once_without_message_uses_default_text(tmp_path: Path) -> None:
    store = build_store(tmp_path, make_once(message=""))
    client = FakeClient()
    tick(make_scheduler(store, client))
    assert client.sent[0][0] == "[@张三] 你设定的时间到了。"


@freeze_time("2026-11-18 12:30:10")
def test_not_due_reminder_is_kept(tmp_path: Path) -> None:
    store = build_store(tmp_path, make_once(trigger_dt="2026-11-19T12:30:00"))
    client = FakeClient()
    tick(make_scheduler(store, client))
    assert client.sent == []
    assert len(store.snapshot()) == 1


@freeze_time("2026-11-18 12:30:10")
def test_send_failure_retries_next_tick(tmp_path: Path) -> None:
    store = build_store(tmp_path, make_once())
    client = FakeClient(fail_times=1)
    scheduler = make_scheduler(store, client)

    tick(scheduler)
    assert client.sent == []
    assert len(store.snapshot()) == 1

    tick(scheduler)
    assert len(client.sent) == 1
    assert store.snapshot() == []


@freeze_time("2026-11-18 12:30:10")
def test_disconnected_client_defers(tmp_path: Path) -> None:
    store = build_store(tmp_path, make_once())
    client = FakeClient(connected=False)
    tick(make_scheduler(store, client))
    assert client.sent == []
    assert len(store.snapshot()) == 1


@freeze_time("2026-11-18 09:02:30")
def test_cron_fires_and_advances(tmp_path: Path) -> None:
    store = build_store(tmp_path, make_cron())
    client = FakeClient()
    tick(make_scheduler(store, client))

    assert len(client.sent) == 1
    reminders = store.snapshot()
    assert len(reminders) == 1
    assert reminders[0].last_fired == "2026-11-18T09:02:00"


@freeze_time("2026-11-18 09:02:30")
def test_cron_restart_after_one_day_fires_once(tmp_path: Path) -> None:
    store = build_store(tmp_path, make_cron(created_at="2026-11-17T09:00:00"))
    client = FakeClient()
    scheduler = make_scheduler(store, client)

    tick(scheduler)
    assert len(client.sent) == 1
    assert store.snapshot()[0].last_fired == "2026-11-18T09:02:00"

    tick(scheduler)
    assert len(client.sent) == 1


@freeze_time("2026-11-18 12:30:10")
def test_expired_once_after_restart_fires_once(tmp_path: Path) -> None:
    store = build_store(tmp_path, make_once(trigger_dt="2026-11-17T12:30:00"))
    client = FakeClient()
    scheduler = make_scheduler(store, client)

    tick(scheduler)
    assert len(client.sent) == 1
    assert store.snapshot() == []

    tick(scheduler)
    assert len(client.sent) == 1


@freeze_time("2026-11-18 12:30:10")
def test_cron_with_bad_expression_is_skipped(tmp_path: Path) -> None:
    store = build_store(tmp_path, make_cron(expr="not a cron"))
    client = FakeClient()
    tick(make_scheduler(store, client))
    assert client.sent == []
    assert len(store.snapshot()) == 1


def test_build_text_single() -> None:
    text, dropped = build_text([make_once()], 500)
    assert text == "[@张三] 喝水"
    assert dropped == []


def test_build_text_empty_message() -> None:
    text, _ = build_text([make_once(message="")], 500)
    assert text == "[@张三] 你设定的时间到了。"


def test_build_text_empty_sender_has_no_mention() -> None:
    text, dropped = build_text([make_once(sender="")], 500)
    assert text == "喝水"
    assert dropped == []

    text, _ = build_text([make_once(sender="", message="")], 500)
    assert text == "你设定的时间到了。"


def test_build_text_truncates_by_entry() -> None:
    reminders = [make_once(f"r{i}", message="m" * 20) for i in range(10)]
    text, dropped = build_text(reminders, 50)
    assert len(text) <= 50
    assert text.endswith("…")
    assert dropped == [f"r{i}" for i in range(1, 10)]


@freeze_time("2026-11-18 12:30:10")
def test_same_time_reminders_merged(tmp_path: Path) -> None:
    store = build_store(
        tmp_path,
        make_once("r1"),
        make_once("r2", sender="李四", message="开会"),
    )
    client = FakeClient()
    tick(make_scheduler(store, client))

    assert len(client.sent) == 1
    assert client.sent[0][0] == "[@张三] 喝水\n[@李四] 开会"
    assert store.snapshot() == []


@freeze_time("2026-11-18 12:30:10")
def test_merged_message_contains_default_text(tmp_path: Path) -> None:
    store = build_store(tmp_path, make_once("r1"), make_once("r2", message=""))
    client = FakeClient()
    tick(make_scheduler(store, client))

    assert client.sent[0][0] == "[@张三] 喝水\n[@张三] 你设定的时间到了。"


@freeze_time("2026-11-18 12:30:10")
def test_different_times_send_separately(tmp_path: Path) -> None:
    store = build_store(
        tmp_path,
        make_once("r1", trigger_dt="2026-11-18T12:30:00"),
        make_once("r2", trigger_dt="2026-11-18T12:30:05"),
    )
    client = FakeClient()
    tick(make_scheduler(store, client))

    assert len(client.sent) == 2
    assert store.snapshot() == []


@freeze_time("2026-11-18 12:30:10")
def test_cron_and_once_same_time_merged(tmp_path: Path) -> None:
    store = build_store(
        tmp_path,
        make_once("r1"),
        make_cron(rid="c1", created_at="2026-11-18T12:29:30"),
    )
    client = FakeClient()
    tick(make_scheduler(store, client))

    assert len(client.sent) == 1
    assert client.sent[0][0] == "[@张三] 喝水\n[@张三] 喝水"
    snapshot = store.snapshot()
    assert [r.id for r in snapshot] == ["c1"]
    assert snapshot[0].last_fired == "2026-11-18T12:30:00"


@freeze_time("2026-11-18 12:30:10")
def test_merged_message_truncated_and_marks_all(tmp_path: Path) -> None:
    reminders = [make_once(f"r{i}", sender=f"用户{i}", message="x" * 20) for i in range(10)]
    store = build_store(tmp_path, *reminders)
    client = FakeClient()
    tick(make_scheduler(store, client, merge_max_chars=100))

    assert len(client.sent) == 1
    text = client.sent[0][0]
    assert len(text) <= 100
    assert text.endswith("…")
    assert store.snapshot() == []


@freeze_time("2026-11-18 12:30:10")
def test_single_oversized_entry_truncated(tmp_path: Path) -> None:
    store = build_store(tmp_path, make_once(message="字" * 200))
    client = FakeClient()
    tick(make_scheduler(store, client, merge_max_chars=30))

    text = client.sent[0][0]
    assert len(text) == 30
    assert text.endswith("…")
    assert store.snapshot() == []


@freeze_time("2026-11-18 12:30:10")
def test_merged_send_failure_keeps_group(tmp_path: Path) -> None:
    store = build_store(tmp_path, make_once("r1"), make_once("r2"))
    client = FakeClient(fail_times=1)
    scheduler = make_scheduler(store, client)

    tick(scheduler)
    assert client.sent == []
    assert len(store.snapshot()) == 2

    tick(scheduler)
    assert len(client.sent) == 1
    assert store.snapshot() == []


@freeze_time("2026-11-18 12:30:10")
def test_wrong_chat_defers_until_switched_back(tmp_path: Path) -> None:
    store = build_store(tmp_path, make_once(chat_title="别的群"))
    client = FakeClient()
    scheduler = make_scheduler(store, client)

    tick(scheduler)
    assert client.sent == []
    assert len(store.snapshot()) == 1

    scheduler.chat_provider = lambda: ("别的群", "group")
    tick(scheduler)
    assert len(client.sent) == 1
    assert client.sent[0][0] == "[@张三] 喝水"
    assert store.snapshot() == []


@freeze_time("2026-11-18 12:30:10")
def test_unbound_reminder_never_fires(tmp_path: Path) -> None:
    store = build_store(tmp_path, make_once(chat_title=""))
    client = FakeClient()
    scheduler = make_scheduler(store, client)

    tick(scheduler)
    scheduler.chat_provider = lambda: ("", "group")
    tick(scheduler)

    assert client.sent == []
    assert len(store.snapshot()) == 1


@freeze_time("2026-11-18 12:30:10")
def test_chat_type_mismatch_defers(tmp_path: Path) -> None:
    store = build_store(tmp_path, make_once(chat_type="group"))
    client = FakeClient()
    scheduler = Scheduler(
        store, client, chat_provider=lambda: (CHAT_TITLE, "friend")
    )

    tick(scheduler)
    assert client.sent == []
    assert len(store.snapshot()) == 1


@freeze_time("2026-11-18 12:30:10")
def test_only_matching_chat_is_sent(tmp_path: Path) -> None:
    store = build_store(
        tmp_path,
        make_once("r1"),
        make_once("r2", chat_title="别的群", message="开会"),
    )
    client = FakeClient()
    tick(make_scheduler(store, client))

    assert len(client.sent) == 1
    assert client.sent[0][0] == "[@张三] 喝水"
    assert [reminder.id for reminder in store.snapshot()] == ["r2"]
