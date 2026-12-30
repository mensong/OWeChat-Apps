# -*- coding: utf-8 -*-
"""骰子猜大小应用配置。

所有玩法参数、钱包地址与发送重试均可通过 config.json 覆盖，
缺省值来自本文件的 dataclass 字段。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Optional


@dataclass
class GameConfig:
    # 网关
    gateway_url: str = "ws://127.0.0.1:8100/api/v1/gateway/ws/app"
    app_id: str = "dice-game"
    token: str = ""

    # 共享数据服务（金币钱包）
    database_url: str = "http://127.0.0.1:8101"
    database_token: str = ""
    database_timeout_seconds: float = 0.5

    # 日志
    log_file: str = "data/logs/disbo.log"
    log_level: str = "INFO"

    # 玩法
    bet_window_seconds: float = 30.0
    late_bet_grace_seconds: float = 10.0
    pin_hold_seconds: float = 90.0
    min_bet: int = 1
    max_bet: int = 500

    # 发送重试
    send_retry_attempts: int = 3
    send_retry_backoff_seconds: float = 1.0

    # 去重缓存条数上限
    seen_message_limit: int = 1000

    # hello.rules 上报的网关匹配规则；None 时使用内置默认（见 app.resolve_rules）
    rules: Optional[list] = None

    @classmethod
    def load(cls, path: Optional[str] = None) -> "GameConfig":
        config = cls()
        if not path:
            _validate(config)
            return config
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            raise ValueError(f"配置文件格式错误：顶层应为对象 {path}")
        known = set(config.__dataclass_fields__)
        for key, value in data.items():
            if key not in known:
                raise ValueError(f"配置文件包含未知键：{key}")
            setattr(config, key, _coerce(key, value))
        _validate(config)
        return config


def _coerce(key: str, value):
    if value is None:
        return None
    field_type = GameConfig.__dataclass_fields__[key].type
    if isinstance(field_type, str):
        field_type = {
            "str": str,
            "float": float,
            "int": int,
            "bool": bool,
            "Optional[list]": list,
        }.get(field_type, object)
    if field_type is bool:
        if isinstance(value, bool):
            return value
        if value in (0, 1):
            return bool(value)
        raise ValueError(f"{key} 必须是布尔值")
    if field_type is int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"{key} 必须是整数")
        return value
    if field_type is float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{key} 必须是数字")
        return float(value)
    if field_type is str:
        if not isinstance(value, str):
            raise ValueError(f"{key} 必须是字符串")
        return value
    if field_type is list:
        if not isinstance(value, list):
            raise ValueError(f"{key} 必须是数组")
        return value
    return value


def _validate(config: GameConfig) -> None:
    for name in (
        "database_timeout_seconds",
        "bet_window_seconds",
        "pin_hold_seconds",
        "send_retry_backoff_seconds",
    ):
        if getattr(config, name) <= 0:
            raise ValueError(f"{name} 必须大于 0")
    if config.pin_hold_seconds <= config.bet_window_seconds:
        raise ValueError(
            "pin_hold_seconds 必须大于 bet_window_seconds，"
            "否则投注窗口内会因置顶到期失去优先询问权"
        )
    if config.late_bet_grace_seconds < 0:
        raise ValueError("late_bet_grace_seconds 不能为负数")
    if config.late_bet_grace_seconds > config.bet_window_seconds:
        raise ValueError(
            "late_bet_grace_seconds 不能大于 bet_window_seconds"
        )
    if config.min_bet < 1:
        raise ValueError("min_bet 不能小于 1")
    if config.max_bet < config.min_bet:
        raise ValueError("max_bet 不能小于 min_bet")
    if config.send_retry_attempts < 1:
        raise ValueError("send_retry_attempts 不能小于 1")
    if config.seen_message_limit < 1:
        raise ValueError("seen_message_limit 不能小于 1")
    if config.rules is not None:
        if not isinstance(config.rules, list) or not config.rules:
            raise ValueError(
                "rules 必须是非空规则列表；留空匹配请删除该键或设为 null"
            )
        for item in config.rules:
            if not isinstance(item, dict) or not item:
                raise ValueError("rules 的每一条都必须是非空对象")
