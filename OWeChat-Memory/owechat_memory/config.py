# -*- coding: utf-8 -*-
"""配置加载与校验。"""

from __future__ import annotations

from dataclasses import dataclass
import json
import logging
from pathlib import Path
from typing import Any, Mapping


class ConfigError(ValueError):
    """配置不合法。"""


DEFAULT_PORT = 8102

DEFAULT_SUMMARY_PROMPT = (
    "你是对话记忆压缩器。把给出的聊天记录和已有摘要合并成一份简洁摘要，"
    "保留群聊背景、人物、事实、偏好、约定和未完成的话题，去掉寒暄、"
    "重复内容和无关的刷屏。直接输出摘要正文，不要加标题或解释。"
)

_VALID_SCOPES = frozenset({"read", "write", "admin"})


@dataclass(frozen=True)
class AppAccount:
    id: str
    token: str
    scopes: frozenset[str]

    def allows(self, scope: str) -> bool:
        return scope in self.scopes or "admin" in self.scopes


@dataclass(frozen=True)
class LLMSettings:
    base_url: str = ""
    model: str = ""
    api_key: str = ""
    chat_path: str = "/v1/chat/completions"
    temperature: float = 0.2
    max_tokens: int = 2000
    timeout_seconds: float = 60.0
    retries: int = 1
    retry_backoff_seconds: float = 1.0
    enable_thinking: bool = False

    @property
    def endpoint(self) -> str:
        return self.base_url.rstrip("/") + "/" + self.chat_path.lstrip("/")


@dataclass(frozen=True)
class CompressionSettings:
    enabled: bool = True
    max_messages: int = 100
    keep_recent: int = 80
    compress_batch: int = 20
    max_context_chars: int = 6000
    hard_max_messages: int = 300
    summary_max_chars: int = 1000
    quiet_seconds: float = 60.0
    tick_seconds: float = 60.0
    retry_seconds: float = 300.0
    max_rounds: int = 3
    prompt: str = DEFAULT_SUMMARY_PROMPT


@dataclass(frozen=True)
class MemoryConfig:
    host: str = "127.0.0.1"
    port: int = DEFAULT_PORT
    db_path: Path = Path("data/memory.db")
    log_dir: Path = Path("data/logs")
    log_file: str = "memory.log"
    level: str = "INFO"
    apps: tuple[AppAccount, ...] = ()
    llm: LLMSettings = LLMSettings()
    compression: CompressionSettings = CompressionSettings()
    base_dir: Path = Path(".")


def load_config(path: str | Path) -> MemoryConfig:
    config_path = Path(path)
    try:
        raw = config_path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ConfigError(f"无法读取配置文件 {config_path}：{exc}") from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ConfigError(f"配置文件不是合法 JSON：{exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError("配置文件顶层必须是对象")
    return config_from_dict(data, config_path.parent)


def config_from_dict(
    data: Mapping[str, Any], base_dir: str | Path
) -> MemoryConfig:
    base = Path(base_dir)
    host = _string(data, "host", "127.0.0.1").strip() or "127.0.0.1"
    port = _integer(data, "port", DEFAULT_PORT, minimum=1, maximum=65535)
    db_path = _directory(data, "db_path", "data/memory.db", base)
    log_dir = _directory(data, "log_dir", "data/logs", base)
    log_file = _string(data, "log_file", "memory.log").strip() or "memory.log"
    level = _log_level(data)

    apps = _accounts(data.get("apps"))
    llm = _llm_settings(data.get("llm"))
    compression = _compression_settings(data.get("compression"), llm)

    return MemoryConfig(
        host=host,
        port=port,
        db_path=db_path,
        log_dir=log_dir,
        log_file=log_file,
        level=level,
        apps=apps,
        llm=llm,
        compression=compression,
        base_dir=base,
    )


def _accounts(raw: Any) -> tuple[AppAccount, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise ConfigError("apps 必须是数组")
    accounts: list[AppAccount] = []
    ids: set[str] = set()
    tokens: set[str] = set()
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            raise ConfigError(f"apps[{index}] 必须是对象")
        app_id = str(item.get("id") or "").strip()
        token = str(item.get("token") or "").strip()
        if not app_id:
            raise ConfigError(f"apps[{index}].id 不能为空")
        if not token:
            raise ConfigError(f"apps[{index}].token 不能为空")
        if app_id in ids:
            raise ConfigError(f"apps.id 重复：{app_id!r}")
        if token in tokens:
            raise ConfigError(f"apps.token 重复：{app_id!r}")
        scopes_raw = item.get("scopes", ["read", "write"])
        if not isinstance(scopes_raw, list) or not all(
            isinstance(scope, str) for scope in scopes_raw
        ):
            raise ConfigError(f"apps[{index}].scopes 必须是字符串数组")
        scopes = frozenset(scope.strip() for scope in scopes_raw if scope.strip())
        unknown = sorted(scopes - _VALID_SCOPES)
        if unknown:
            raise ConfigError(
                f"apps[{index}].scopes 存在未知权限：{', '.join(unknown)}"
            )
        if not scopes:
            raise ConfigError(f"apps[{index}].scopes 不能为空")
        ids.add(app_id)
        tokens.add(token)
        accounts.append(AppAccount(id=app_id, token=token, scopes=scopes))
    return tuple(accounts)


def _llm_settings(raw: Any) -> LLMSettings:
    if raw is None:
        return LLMSettings()
    if not isinstance(raw, dict):
        raise ConfigError("llm 必须是对象")
    base_url = _string(raw, "base_url", "").strip()
    model = _string(raw, "model", "").strip()
    chat_path = _string(raw, "chat_path", "/v1/chat/completions").strip()
    if not chat_path:
        chat_path = "/v1/chat/completions"
    return LLMSettings(
        base_url=base_url,
        model=model,
        api_key=_string(raw, "api_key", ""),
        chat_path="/" + chat_path.lstrip("/"),
        temperature=_number(raw, "temperature", 0.2, minimum=0.0, maximum=2.0),
        max_tokens=_integer(raw, "max_tokens", 2000, minimum=100, maximum=8192),
        timeout_seconds=_number(
            raw, "timeout_seconds", 60.0, minimum=1.0, maximum=600.0
        ),
        retries=_integer(raw, "retries", 1, minimum=0, maximum=5),
        retry_backoff_seconds=_number(
            raw, "retry_backoff_seconds", 1.0, minimum=0.0, maximum=30.0
        ),
        enable_thinking=_boolean(raw, "enable_thinking", False),
    )


def _compression_settings(
    raw: Any, llm: LLMSettings
) -> CompressionSettings:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ConfigError("compression 必须是对象")
    enabled = _boolean(raw, "enabled", True)
    max_messages = _integer(
        raw, "max_messages", 100, minimum=4, maximum=5000
    )
    keep_recent = _integer(
        raw, "keep_recent", 80, minimum=1, maximum=4999
    )
    if keep_recent >= max_messages:
        raise ConfigError(
            "compression.keep_recent 必须小于 compression.max_messages"
        )
    compress_batch = _integer(
        raw, "compress_batch", 20, minimum=1, maximum=5000
    )
    hard_max_messages = _integer(
        raw, "hard_max_messages", 300, minimum=max_messages, maximum=50000
    )
    max_context_chars = _integer(
        raw, "max_context_chars", 6000, minimum=200, maximum=50000
    )
    summary_max_chars = _integer(
        raw, "summary_max_chars", 1000, minimum=50, maximum=4000
    )
    prompt = _string(raw, "prompt", DEFAULT_SUMMARY_PROMPT).strip()
    if not prompt:
        prompt = DEFAULT_SUMMARY_PROMPT

    if enabled:
        if not llm.base_url.startswith(("http://", "https://")):
            raise ConfigError(
                "compression.enabled 为 true 时 llm.base_url 必须以 "
                "http:// 或 https:// 开头"
            )
        if not llm.model:
            raise ConfigError(
                "compression.enabled 为 true 时 llm.model 不能为空"
            )

    return CompressionSettings(
        enabled=enabled,
        max_messages=max_messages,
        keep_recent=keep_recent,
        compress_batch=compress_batch,
        max_context_chars=max_context_chars,
        hard_max_messages=hard_max_messages,
        summary_max_chars=summary_max_chars,
        quiet_seconds=_number(
            raw, "quiet_seconds", 60.0, minimum=0.0, maximum=3600.0
        ),
        tick_seconds=_number(
            raw, "tick_seconds", 60.0, minimum=1.0, maximum=3600.0
        ),
        retry_seconds=_number(
            raw, "retry_seconds", 300.0, minimum=0.0, maximum=86400.0
        ),
        max_rounds=_integer(raw, "max_rounds", 3, minimum=1, maximum=20),
        prompt=prompt,
    )


def _string(section: Mapping[str, Any], key: str, default: str) -> str:
    value = section.get(key, default)
    if value is None:
        return default
    if not isinstance(value, str):
        raise ConfigError(f"{key} 必须是字符串")
    return value


def _number(
    section: Mapping[str, Any],
    key: str,
    default: float,
    *,
    minimum: float,
    maximum: float,
) -> float:
    value = section.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{key} 必须是数字")
    number = float(value)
    if number < minimum or number > maximum:
        raise ConfigError(f"{key} 必须在 {minimum} 到 {maximum} 之间")
    return number


def _integer(
    section: Mapping[str, Any],
    key: str,
    default: int,
    *,
    minimum: int,
    maximum: int,
) -> int:
    value = section.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{key} 必须是整数")
    if value < minimum or value > maximum:
        raise ConfigError(f"{key} 必须在 {minimum} 到 {maximum} 之间")
    return value


def _boolean(section: Mapping[str, Any], key: str, default: bool) -> bool:
    value = section.get(key, default)
    if not isinstance(value, bool):
        raise ConfigError(f"{key} 必须是布尔值")
    return value


def _directory(
    section: Mapping[str, Any], key: str, default: str, base: Path
) -> Path:
    raw = _string(section, key, default).strip() or default
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = base / path
    return path


def _log_level(data: Mapping[str, Any]) -> str:
    level = _string(data, "level", "INFO").strip().upper()
    if not isinstance(logging.getLevelName(level), int):
        raise ConfigError(f"level 不合法：{level}")
    return level
