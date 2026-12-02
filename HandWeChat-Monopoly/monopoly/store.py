# -*- coding: utf-8 -*-
"""对局状态持久化：临时文件写入后原子替换。"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from pathlib import Path

from .models import GameState

SCHEMA_VERSION = 2


class StateStore:
    def __init__(self, path: str | Path, logger: logging.Logger | None = None) -> None:
        self.path = Path(path)
        self.logger = logger or logging.getLogger("monopoly.store")

    def load(self) -> dict[str, GameState]:
        if not self.path.exists():
            return {}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            self.logger.warning("读取状态文件失败：%s", exc)
            return {}
        if not isinstance(raw, dict) or raw.get("version") != SCHEMA_VERSION:
            self.logger.warning("状态文件版本不匹配，忽略旧数据")
            return {}
        games: dict[str, GameState] = {}
        for title, value in (raw.get("games") or {}).items():
            if not isinstance(value, dict):
                continue
            try:
                state = GameState.from_dict(value)
            except (TypeError, ValueError) as exc:
                self.logger.warning("跳过损坏的对局「%s」：%s", title, exc)
                continue
            if state.chat_title:
                games[state.chat_title] = state
        return games

    def save(self, games: dict[str, GameState]) -> None:
        payload = {
            "version": SCHEMA_VERSION,
            "games": {title: state.to_dict() for title, state in games.items()},
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = ""
        try:
            fd, temp_path = tempfile.mkstemp(
                prefix=self.path.name + ".",
                suffix=".tmp",
                dir=str(self.path.parent),
            )
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, self.path)
        except OSError as exc:
            self.logger.warning("写入状态文件失败：%s", exc)
            if temp_path and os.path.exists(temp_path):
                try:
                    os.unlink(temp_path)
                except OSError:
                    pass
