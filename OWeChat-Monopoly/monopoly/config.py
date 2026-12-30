# -*- coding: utf-8 -*-
"""应用配置。"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


@dataclass
class AppConfig:
    gateway_url: str = "ws://127.0.0.1:8100/api/v1/gateway/ws/app"
    app_id: str = "monopoly"
    token: str = "monopoly-token"
    hold_seconds: float = 600
    turn_timeout_seconds: float = 120
    remind_seconds: float = 30
    start_money: int = 1500
    min_players: int = 2
    max_players: int = 4
    max_rounds: int = 30
    state_file: str = "data/games.json"
    log_file: str = "data/logs/monopoly.log"
    board_image: bool = True
    board_font: str = ""
    mention_players: bool = True
    reconnect_seconds: float = 3.0
    database_url: str = "http://127.0.0.1:8101"
    database_token: str = "monopoly-token"
    reward_enabled: bool = False
    winner_coins: int = 1000
    winner_charm: float = 5.0
    participant_coins: int = 200
    participant_charm: float = 0.0
    reward_timeout_seconds: float = 3.0

    @classmethod
    def load(cls, path: str | Path = "config.json") -> "AppConfig":
        config = cls()
        file_path = Path(path)
        if file_path.exists():
            raw = json.loads(file_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("配置文件必须是 JSON 对象")
            _apply(config, raw)
        return config

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _apply(config: AppConfig, raw: dict[str, Any]) -> None:
    for key, value in raw.items():
        if not hasattr(config, key):
            continue
        current = getattr(config, key)
        if isinstance(current, bool):
            setattr(config, key, bool(value))
        elif isinstance(current, int) and not isinstance(current, bool):
            setattr(config, key, int(value))
        elif isinstance(current, float):
            setattr(config, key, float(value))
        else:
            setattr(config, key, str(value))
