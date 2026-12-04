"""stock-game 配置加载与校验。"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

DEFAULT_RULES = [
    {"regex": r"^(股票帮助|炒股帮助)\s*$"},
    {"regex": r"^(行情|报价)\s+\S{1,32}\s*$"},
    {"regex": r"^(买入|买)\s+\S{1,32}\s+\d{1,7}\s*$"},
    {"regex": r"^(卖出|卖)\s+\S{1,32}\s+\d{1,7}\s*$"},
    {"regex": r"^(持仓|我的持仓|资产|我的资产|账户|我的账户)\s*$"},
    {"regex": r"^(排行|排行榜|股票排行)\s*\d{0,2}\s*$"},
    {"regex": r"^(注册公司|创建公司)\s+\S{1,16}\s*$"},
    {"regex": r"^公司列表\s*$"},
    {"regex": r"^(我的公司|公司详情)\s*\S{0,16}\s*$"},
]


class ConfigError(Exception):
    pass


@dataclass
class AppConfig:
    gateway_url: str = "ws://127.0.0.1:8100/api/v1/gateway/ws/app"
    app_id: str = "stock-game"
    app_token: str = ""
    app_token_env: str = "STOCK_GAME_TOKEN"
    database_url: str = "http://127.0.0.1:8101"
    database_token: str = ""
    database_token_env: str = "STOCK_GAME_DB_TOKEN"
    database_timeout_seconds: float = 1.5
    welcome_coins: int = 1000
    company_register_fee_coins: int = 500
    company_cash_from_fee_coins: int = 300
    season_days: int = 7
    max_trades_per_day: int = 50
    max_trade_amount_coins: int = 5000
    universe_path: str = "universe.json"
    tick_seconds: float = 5.0
    settle_interval_seconds: float = 60.0
    log_file: str = "data/logs/stock_game.log"
    log_level: str = "INFO"
    reconnect_seconds: float = 3.0
    rules: Optional[list] = field(default=None)

    @classmethod
    def load(cls, path: str | Path) -> "AppConfig":
        p = Path(path)
        if not p.exists():
            raise ConfigError(f"config file not found: {p}")
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ConfigError(f"invalid JSON in {p}: {exc}") from exc
        if not isinstance(raw, dict):
            raise ConfigError("config root must be a JSON object")
        config = cls()
        known = set(config.__dataclass_fields__)
        for key, value in raw.items():
            if key not in known:
                raise ConfigError(f"unknown config key: {key}")
            setattr(config, key, _coerce(key, value))
        _validate(config)
        config._base_dir = str(p.parent)  # type: ignore[attr-defined]
        return config

    def app_token_value(self) -> str:
        return os.environ.get(self.app_token_env) or self.app_token

    def database_token_value(self) -> str:
        return os.environ.get(self.database_token_env) or self.database_token

    def resolved_universe_path(self) -> Path:
        base = Path(getattr(self, "_base_dir", "."))
        path = Path(self.universe_path)
        return path if path.is_absolute() else base / path

    def resolved_log_file(self) -> Path:
        base = Path(getattr(self, "_base_dir", "."))
        path = Path(self.log_file)
        return path if path.is_absolute() else base / path

    def rules_value(self) -> list:
        return self.rules if self.rules is not None else DEFAULT_RULES


_INT_FIELDS = {
    "welcome_coins", "company_register_fee_coins",
    "company_cash_from_fee_coins", "season_days", "max_trades_per_day",
    "max_trade_amount_coins",
}
_FLOAT_FIELDS = {
    "database_timeout_seconds", "tick_seconds", "settle_interval_seconds",
    "reconnect_seconds",
}
_STR_FIELDS = {
    "gateway_url", "app_id", "app_token", "app_token_env", "database_url",
    "database_token", "database_token_env", "universe_path", "log_file",
    "log_level",
}


def _coerce(key: str, value):
    if key == "rules":
        if value is None:
            return None
        if not isinstance(value, list) or not value:
            raise ConfigError("rules must be a non-empty list or null")
        for item in value:
            if not isinstance(item, dict) or not item:
                raise ConfigError("rules items must be non-empty objects")
        return value
    if key in _INT_FIELDS:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ConfigError(f"{key} must be an integer")
        return value
    if key in _FLOAT_FIELDS:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ConfigError(f"{key} must be a number")
        return float(value)
    if key in _STR_FIELDS:
        if not isinstance(value, str):
            raise ConfigError(f"{key} must be a string")
        return value
    return value


def _validate(config: AppConfig) -> None:
    if not config.app_id:
        raise ConfigError("app_id is required")
    if not config.gateway_url.startswith(("ws://", "wss://")):
        raise ConfigError("gateway_url must start with ws:// or wss://")
    if not config.database_url.startswith(("http://", "https://")):
        raise ConfigError("database_url must start with http:// or https://")
    for name in _FLOAT_FIELDS:
        if getattr(config, name) <= 0:
            raise ConfigError(f"{name} must be > 0")
    for name in ("welcome_coins", "season_days", "max_trades_per_day",
                 "max_trade_amount_coins"):
        if getattr(config, name) <= 0:
            raise ConfigError(f"{name} must be > 0")
    if config.company_register_fee_coins <= 0:
        raise ConfigError("company_register_fee_coins must be > 0")
    if not 0 <= config.company_cash_from_fee_coins \
            <= config.company_register_fee_coins:
        raise ConfigError(
            "company_cash_from_fee_coins must be within registration fee")
    for item in config.rules_value():
        regex = item.get("regex")
        if regex is not None:
            try:
                re.compile(regex)
            except (TypeError, re.error) as exc:
                raise ConfigError(f"invalid rule regex {regex!r}: {exc}")
