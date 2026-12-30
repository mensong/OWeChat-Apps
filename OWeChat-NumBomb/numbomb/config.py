# -*- coding: utf-8 -*-
"""数字炸弹群游戏配置。

所有超时、范围表、惩罚池等均为可配置项，默认值来自本文件，
可通过 config.json 覆盖。
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Optional


DEFAULT_RANGE_TABLE = {3: 100, 5: 200, 9: 500, 13: 1000}

DEFAULT_PENALTIES = [
    "唱一句歌",
    "讲一个笑话",
    "模仿一个经典表情或口头禅",
    "做3个深蹲",
    "回答一个无伤大雅的真心话",
    "用方言说一句话",
]


@dataclass
class GameConfig:
    gateway_url: str = "ws://127.0.0.1:8100/api/v1/gateway/ws/app"
    app_id: str = "number-bomb"
    token: str = ""
    log_file: str = "logs/numbomb.log"
    log_level: str = "INFO"

    # 玩法
    min_players: int = 3
    # 已报名人数下限 -> 数字范围上限
    range_table: dict = field(default_factory=lambda: dict(DEFAULT_RANGE_TABLE))
    penalties: list = field(default_factory=lambda: list(DEFAULT_PENALTIES))
    # 是否兼容 "报数 50" 格式；False 时只识别纯整数
    allow_baosu_prefix: bool = True

    # hello.rules 上报的网关匹配规则；None（缺省或 JSON null）时使用内置默认
    # （由引擎指令常量推导，见 app.resolve_rules），显式列表整体覆盖。
    # 空列表按接入文档等价于"全匹配"，业务应用不应上报，配置校验直接拒绝。
    rules: Optional[list] = None

    # 超时（秒）
    signup_timeout_seconds: float = 600.0
    turn_timeout_seconds: float = 60.0
    turn_remind_seconds: float = 30.0
    idle_timeout_seconds: float = 900.0

    # 置顶：consume 时携带的续期时长，需大于 signup_timeout_seconds，
    # 否则报名阶段会因置顶到期失去优先询问权
    pin_hold_seconds: float = 720.0

    # 发送重试
    send_retry_attempts: int = 3
    send_retry_backoff_seconds: float = 1.0

    # 消息去重缓存条数上限
    seen_message_limit: int = 1000

    @classmethod
    def load(cls, path: Optional[str] = None) -> "GameConfig":
        """从 JSON 文件加载配置，缺省键使用默认值。"""
        config = cls()
        if not path:
            return config
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            raise ValueError(f"配置文件格式错误：顶层应为对象 {path}")
        known = {f: getattr(config, f) for f in config.__dataclass_fields__}
        for key, value in data.items():
            if key not in known:
                raise ValueError(f"配置文件包含未知键：{key}")
            default = known[key]
            if default is None or isinstance(default, (dict, list)):
                setattr(config, key, value)
            else:
                setattr(config, key, type(default)(value))
        _validate(config)
        return config


def _validate(config: GameConfig) -> None:
    if config.min_players < 1:
        raise ValueError("min_players 不能小于 1")
    for name in (
        "signup_timeout_seconds",
        "turn_timeout_seconds",
        "turn_remind_seconds",
        "idle_timeout_seconds",
        "pin_hold_seconds",
    ):
        if getattr(config, name) <= 0:
            raise ValueError(f"{name} 必须大于 0")
    table = config.range_table
    if not isinstance(table, dict) or not table:
        raise ValueError("range_table 不能为空")
    parsed = {}
    for key, value in table.items():
        try:
            n = int(key)
        except (TypeError, ValueError):
            raise ValueError(f"range_table 键必须是人数下限整数：{key!r}")
        if int(value) < 0:
            raise ValueError(f"range_table 值不能为负：{key!r}={value!r}")
        parsed[n] = int(value)
    config.range_table = parsed
    if not config.penalties or not all(isinstance(p, str) for p in config.penalties):
        raise ValueError("penalties 必须是非空字符串列表")
    if config.rules is not None:
        if not isinstance(config.rules, list) or not config.rules:
            raise ValueError(
                "rules 必须是非空规则列表；留空匹配请删除该键或设为 null"
                "（不上报，走兼容模式），业务应用不应上报 rules: []"
            )
        for item in config.rules:
            if not isinstance(item, dict) or not item:
                raise ValueError("rules 的每一条都必须是非空对象")


def range_max_for(config: GameConfig, player_count: int) -> int:
    """按已报名人数查数字范围上限。"""
    best = None
    for threshold in sorted(config.range_table):
        if player_count >= threshold:
            best = threshold
    if best is None:
        smallest = min(config.range_table)
        logging.getLogger(__name__).warning(
            "报名人数 %s 小于 range_table 最小档 %s，使用最小档范围",
            player_count,
            smallest,
        )
        best = smallest
    return config.range_table[best]
