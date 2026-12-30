# -*- coding: utf-8 -*-
"""提醒存储：内存字典 + 原子落盘 JSON。"""

from __future__ import annotations

import json
import logging
import os
import threading
from dataclasses import replace
from pathlib import Path

from .models import Reminder

log = logging.getLogger("reminder.store")


class ReminderStore:
    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)
        self._lock = threading.Lock()
        self._items: dict[str, Reminder] = {}
        self._load()

    def add(self, reminder: Reminder) -> None:
        with self._lock:
            items = dict(self._items)
            items[reminder.id] = reminder
            self._persist(items)
            self._items = items

    def remove(self, reminder_id: str) -> None:
        with self._lock:
            if reminder_id not in self._items:
                return
            items = dict(self._items)
            del items[reminder_id]
            self._persist(items)
            self._items = items

    def update(self, reminder: Reminder) -> None:
        with self._lock:
            if reminder.id not in self._items:
                raise KeyError(f"提醒不存在：{reminder.id}")
            items = dict(self._items)
            items[reminder.id] = reminder
            self._persist(items)
            self._items = items

    def get(self, reminder_id: str) -> Reminder | None:
        with self._lock:
            reminder = self._items.get(reminder_id)
            return replace(reminder) if reminder is not None else None

    def snapshot(self) -> list[Reminder]:
        with self._lock:
            return [replace(r) for r in self._items.values()]

    def _load(self) -> None:
        try:
            text = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return
        except OSError:
            log.error("读取提醒文件失败，按空列表启动：%s", self._path, exc_info=True)
            return
        try:
            data = json.loads(text)
            if not isinstance(data, list):
                raise ValueError("提醒文件内容必须是数组")
            self._items = {r.id: r for r in (Reminder.from_dict(item) for item in data)}
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            log.error("提醒文件损坏，按空列表启动：%s", self._path, exc_info=True)
            self._items = {}

    def _persist(self, items: dict[str, Reminder]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self._path.with_name(self._path.name + ".tmp")
        payload = json.dumps(
            [r.to_dict() for r in items.values()], ensure_ascii=False, indent=2
        )
        try:
            with open(tmp_path, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, self._path)
        except OSError:
            try:
                tmp_path.unlink()
            except OSError:
                pass
            raise
