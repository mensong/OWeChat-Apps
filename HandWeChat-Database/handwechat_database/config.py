"""配置加载与校验。"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8101
DEFAULT_DB_PATH = "data/handwechat.db"
DEFAULT_LOG_DIR = "data/logs"

VALID_SCOPES = frozenset({"economy", "game", "admin", "stock"})

DEFAULT_SETTINGS = {
    "initial_coins": 200,
    "charm_base": 10.0,
    "charm_decay_period_days": 7,
    "charm_decay_rate": 0.10,
}


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class AppAccount:
    id: str
    token: str
    scopes: frozenset[str]


@dataclass
class ServiceConfig:
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    db_path: str = DEFAULT_DB_PATH
    log_dir: str = DEFAULT_LOG_DIR
    busy_timeout_ms: int = 5000
    tx_idle_seconds: float = 15.0
    apps: list[AppAccount] = field(default_factory=list)
    settings: dict = field(default_factory=lambda: dict(DEFAULT_SETTINGS))


def _parse_apps(raw) -> list[AppAccount]:
    if not isinstance(raw, list) or not raw:
        raise ConfigError("apps must be a non-empty list")
    apps: list[AppAccount] = []
    seen_ids: set[str] = set()
    seen_tokens: set[str] = set()
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            raise ConfigError(f"apps[{i}] must be an object")
        app_id = item.get("id")
        token = item.get("token")
        scopes = item.get("scopes")
        if not isinstance(app_id, str) or not app_id.strip():
            raise ConfigError(f"apps[{i}].id must be a non-empty string")
        if app_id in seen_ids:
            raise ConfigError(f"duplicate app id: {app_id}")
        if not isinstance(token, str) or not token:
            raise ConfigError(f"apps[{i}].token must be a non-empty string")
        if token in seen_tokens:
            raise ConfigError(f"duplicate app token for {app_id}")
        if not isinstance(scopes, list) or not scopes:
            raise ConfigError(f"apps[{i}].scopes must be a non-empty list")
        unknown = set(scopes) - VALID_SCOPES
        if unknown:
            raise ConfigError(f"apps[{i}] has unknown scopes: {sorted(unknown)}")
        seen_ids.add(app_id)
        seen_tokens.add(token)
        apps.append(AppAccount(id=app_id, token=token,
                               scopes=frozenset(scopes)))
    return apps


def _parse_settings(raw) -> dict:
    if raw is None:
        return dict(DEFAULT_SETTINGS)
    if not isinstance(raw, dict):
        raise ConfigError("settings must be an object")
    merged = dict(DEFAULT_SETTINGS)
    for key, value in raw.items():
        if key not in DEFAULT_SETTINGS:
            raise ConfigError(f"unknown settings key: {key}")
        merged[key] = value
    _validate_settings(merged)
    return merged


def _validate_settings(settings: dict) -> None:
    initial = settings["initial_coins"]
    if isinstance(initial, bool) or not isinstance(initial, int) or initial < 0:
        raise ConfigError("settings.initial_coins must be int >= 0")
    base = settings["charm_base"]
    if isinstance(base, bool) or not isinstance(base, (int, float)) or base < 0:
        raise ConfigError("settings.charm_base must be number >= 0")
    period = settings["charm_decay_period_days"]
    if isinstance(period, bool) or not isinstance(period, int) or period <= 0:
        raise ConfigError("settings.charm_decay_period_days must be int > 0")
    rate = settings["charm_decay_rate"]
    if isinstance(rate, bool) or not isinstance(rate, (int, float)) \
            or not 0 <= rate < 1:
        raise ConfigError("settings.charm_decay_rate must be in [0, 1)")


def load_config(path: str | Path) -> ServiceConfig:
    p = Path(path)
    if not p.exists():
        raise ConfigError(f"config file not found: {p}")
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ConfigError(f"invalid JSON in {p}: {e}")
    if not isinstance(raw, dict):
        raise ConfigError("config root must be a JSON object")

    host = raw.get("host", DEFAULT_HOST)
    if not isinstance(host, str) or not host:
        raise ConfigError("host must be a non-empty string")
    port = raw.get("port", DEFAULT_PORT)
    if isinstance(port, bool) or not isinstance(port, int) or not 0 < port < 65536:
        raise ConfigError("port must be an int in 1..65535")
    db_path = raw.get("db_path", DEFAULT_DB_PATH)
    if not isinstance(db_path, str) or not db_path:
        raise ConfigError("db_path must be a non-empty string")
    log_dir = raw.get("log_dir", DEFAULT_LOG_DIR)
    if not isinstance(log_dir, str) or not log_dir:
        raise ConfigError("log_dir must be a non-empty string")
    busy_timeout = raw.get("busy_timeout_ms", 5000)
    if isinstance(busy_timeout, bool) or not isinstance(busy_timeout, int) \
            or busy_timeout < 0:
        raise ConfigError("busy_timeout_ms must be int >= 0")
    tx_idle = raw.get("tx_idle_seconds", 15)
    if isinstance(tx_idle, bool) or not isinstance(tx_idle, (int, float)) \
            or tx_idle <= 0:
        raise ConfigError("tx_idle_seconds must be number > 0")

    return ServiceConfig(
        host=host,
        port=port,
        db_path=db_path,
        log_dir=log_dir,
        busy_timeout_ms=busy_timeout,
        tx_idle_seconds=float(tx_idle),
        apps=_parse_apps(raw.get("apps")),
        settings=_parse_settings(raw.get("settings")),
    )
