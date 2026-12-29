# -*- coding: utf-8 -*-
"""配置文件加载、校验与热加载。"""

from __future__ import annotations

from dataclasses import dataclass
import json
import logging
from pathlib import Path
from string import Formatter
from typing import Optional

from .llm import IntentCommand, IntentSlot, LLMSettings
from .normalize import ConfigError, Normalizer

DEFAULT_URL = "ws://127.0.0.1:8100/api/v1/gateway/ws/app"
DEFAULT_APP_ID = "dispatch"

_CONFIG_FIELDS = {
    "gateway",
    "bot_names",
    "canonical_mention",
    "mention",
    "keyword_replace",
    "normalize",
    "commands",
    "regex_aliases",
    "llm",
    "memory",
    "emit_extra",
    "append_notice",
    "skip_non_text",
}


@dataclass(frozen=True)
class GatewaySettings:
    url: str = DEFAULT_URL
    app_id: str = DEFAULT_APP_ID
    token: str = ""
    reconnect_seconds: float = 3.0


@dataclass(frozen=True)
class MemorySettings:
    enabled: bool = False
    base_url: str = "http://127.0.0.1:8102"
    token: str = ""
    timeout_seconds: float = 0.5
    record: bool = True
    context_messages: int = 8
    context_chars: int = 800


@dataclass(frozen=True)
class DispatchConfig:
    gateway: GatewaySettings
    normalizer: Normalizer
    llm: LLMSettings = LLMSettings()
    memory: MemorySettings = MemorySettings()
    emit_extra: bool = True
    append_notice: bool = False
    skip_non_text: bool = True
    path: str = ""


def load_config(path: str | Path) -> DispatchConfig:
    """读取并校验配置文件。"""

    file_path = Path(path)
    try:
        text = file_path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ConfigError(f"无法读取配置文件 {file_path}：{exc}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ConfigError(f"配置文件 {file_path} 不是合法 JSON：{exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError("配置文件顶层必须是对象")
    unknown = sorted(set(data) - _CONFIG_FIELDS)
    if unknown:
        raise ConfigError(f"配置存在未知字段：{', '.join(unknown)}")

    gateway_raw = data.get("gateway") or {}
    if not isinstance(gateway_raw, dict):
        raise ConfigError("gateway 必须是对象")
    unknown = sorted(
        set(gateway_raw) - {"url", "app_id", "token", "reconnect_seconds"}
    )
    if unknown:
        raise ConfigError(f"gateway 存在未知字段：{', '.join(unknown)}")

    app_id = str(gateway_raw.get("app_id") or DEFAULT_APP_ID).strip()
    if not app_id:
        raise ConfigError("gateway.app_id 不能为空")
    reconnect_seconds = gateway_raw.get("reconnect_seconds", 3.0)
    if isinstance(reconnect_seconds, bool) or not isinstance(
        reconnect_seconds, (int, float)
    ):
        raise ConfigError("gateway.reconnect_seconds 必须是数字")
    reconnect_seconds = float(reconnect_seconds)
    if reconnect_seconds < 0.5:
        raise ConfigError("gateway.reconnect_seconds 不能小于 0.5")

    gateway = GatewaySettings(
        url=str(gateway_raw.get("url") or DEFAULT_URL).strip() or DEFAULT_URL,
        app_id=app_id,
        token=str(gateway_raw.get("token") or ""),
        reconnect_seconds=reconnect_seconds,
    )
    normalizer = Normalizer.from_dict(data)
    llm = _parse_llm(data.get("llm"))
    memory = _parse_memory(data.get("memory"))

    return DispatchConfig(
        gateway=gateway,
        normalizer=normalizer,
        llm=llm,
        memory=memory,
        emit_extra=_as_bool(data.get("emit_extra", True), "emit_extra"),
        append_notice=_as_bool(
            data.get("append_notice", False), "append_notice"
        ),
        skip_non_text=_as_bool(
            data.get("skip_non_text", True), "skip_non_text"
        ),
        path=str(file_path),
    )


class ConfigStore:
    """按 mtime 热加载配置；加载失败时保留旧配置。"""

    def __init__(
        self,
        path: str | Path,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self.path = Path(path)
        self.logger = logger or logging.getLogger("handwechat_dispatch")
        self._mtime_ns: Optional[int] = None
        self._config: Optional[DispatchConfig] = None
        self._load(force=True)

    def current(self) -> DispatchConfig:
        try:
            mtime_ns = self.path.stat().st_mtime_ns
        except OSError:
            assert self._config is not None
            return self._config
        if mtime_ns != self._mtime_ns:
            self._load(force=False)
        assert self._config is not None
        return self._config

    def _load(self, *, force: bool) -> None:
        try:
            mtime_ns = self.path.stat().st_mtime_ns
        except OSError as exc:
            if force or self._config is None:
                raise ConfigError(f"无法读取配置文件 {self.path}：{exc}") from exc
            return
        try:
            config = load_config(self.path)
        except Exception:
            self._mtime_ns = mtime_ns
            if force or self._config is None:
                raise
            self.logger.exception("配置热加载失败，继续使用旧配置：%s", self.path)
            return

        old = self._config
        self._config = config
        self._mtime_ns = mtime_ns
        for warning in config.normalizer.warnings:
            self.logger.warning(warning)
        if old is not None:
            if old.gateway != config.gateway:
                self.logger.warning(
                    "gateway 连接配置已变更，重启进程后生效"
                )
            self.logger.info("配置已热加载：%s", self.path)
        else:
            self.logger.info("配置已加载：%s", self.path)


def _as_bool(value, field: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(f"{field} 必须是布尔值")
    return value


def _as_number(
    value, field: str, minimum: float, maximum: float
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{field} 必须是数字")
    number = float(value)
    if number < minimum or number > maximum:
        raise ConfigError(f"{field} 必须在 {minimum} 到 {maximum} 之间")
    return number


def _as_int(value, field: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{field} 必须是整数")
    if value < minimum or value > maximum:
        raise ConfigError(f"{field} 必须在 {minimum} 到 {maximum} 之间")
    return value


def _as_string_list(value, field: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(
        isinstance(item, str) for item in value
    ):
        raise ConfigError(f"{field} 必须是字符串数组")
    return [item.strip() for item in value if item.strip()]


def _check_unknown(data: dict, allowed: set[str], field: str) -> None:
    unknown = sorted(set(data) - allowed)
    if unknown:
        raise ConfigError(f"{field} 存在未知字段：{', '.join(unknown)}")


def _template_fields(template: str, field: str) -> list[str]:
    try:
        parsed = list(Formatter().parse(template))
    except ValueError as exc:
        raise ConfigError(f"{field} 不是合法模板：{exc}") from exc
    names: list[str] = []
    for _literal, name, _spec, _conversion in parsed:
        if name is None:
            continue
        if not name or name.isdigit():
            raise ConfigError(f"{field} 不支持位置参数，请写成 {{槽位名}}")
        if name not in names:
            names.append(name)
    return names


def _parse_intent_command(raw, field: str) -> IntentCommand:
    if not isinstance(raw, dict):
        raise ConfigError(f"{field} 必须是对象")
    _check_unknown(
        raw, {"name", "template", "description", "slots", "examples"}, field
    )

    name = str(raw.get("name") or "").strip()
    if not name:
        raise ConfigError(f"{field}.name 不能为空")
    template = str(raw.get("template") or "").strip()
    if not template:
        raise ConfigError(f"{field}.template 不能为空")

    slots_raw = raw.get("slots", {})
    if slots_raw is None:
        slots_raw = {}
    if not isinstance(slots_raw, dict):
        raise ConfigError(f"{field}.slots 必须是对象")
    slots: list[IntentSlot] = []
    for slot_name, value in slots_raw.items():
        name_text = str(slot_name).strip()
        if not name_text:
            raise ConfigError(f"{field}.slots 的槽位名不能为空")
        slot_field = f"{field}.slots.{name_text}"
        if isinstance(value, str):
            description = value.strip()
            required = True
        elif isinstance(value, dict):
            _check_unknown(value, {"description", "required"}, slot_field)
            description = str(value.get("description") or "").strip()
            required = _as_bool(
                value.get("required", True), f"{slot_field}.required"
            )
        else:
            raise ConfigError(f"{slot_field} 必须是字符串或对象")
        slots.append(
            IntentSlot(
                name=name_text,
                description=description,
                required=required,
            )
        )

    declared = {slot.name for slot in slots}
    for template_field in _template_fields(template, f"{field}.template"):
        if template_field not in declared:
            raise ConfigError(
                f"{field}.template 使用了未声明的槽位：{template_field!r}"
            )

    return IntentCommand(
        name=name,
        template=template,
        description=str(raw.get("description") or "").strip(),
        slots=tuple(slots),
        examples=tuple(
            _as_string_list(raw.get("examples", []), f"{field}.examples")
        ),
    )


def _parse_memory(raw) -> MemorySettings:
    if raw is None:
        return MemorySettings()
    if not isinstance(raw, dict):
        raise ConfigError("memory 必须是对象")
    _check_unknown(
        raw,
        {
            "enabled",
            "base_url",
            "token",
            "timeout_seconds",
            "record",
            "context_messages",
            "context_chars",
        },
        "memory",
    )

    enabled = _as_bool(raw.get("enabled", False), "memory.enabled")
    base_url = str(raw.get("base_url") or "").strip()
    if enabled:
        if not base_url.startswith(("http://", "https://")):
            raise ConfigError(
                "memory.base_url 必须以 http:// 或 https:// 开头"
            )
    return MemorySettings(
        enabled=enabled,
        base_url=base_url or "http://127.0.0.1:8102",
        token=str(raw.get("token") or ""),
        timeout_seconds=_as_number(
            raw.get("timeout_seconds", 0.5),
            "memory.timeout_seconds",
            0.1,
            5.0,
        ),
        record=_as_bool(raw.get("record", True), "memory.record"),
        context_messages=_as_int(
            raw.get("context_messages", 8),
            "memory.context_messages",
            1,
            50,
        ),
        context_chars=_as_int(
            raw.get("context_chars", 800),
            "memory.context_chars",
            200,
            4000,
        ),
    )


def _parse_llm(raw) -> LLMSettings:
    if raw is None:
        return LLMSettings()
    if not isinstance(raw, dict):
        raise ConfigError("llm 必须是对象")
    _check_unknown(
        raw,
        {
            "enabled",
            "base_url",
            "chat_path",
            "api_key",
            "model",
            "temperature",
            "max_tokens",
            "timeout_seconds",
            "retries",
            "retry_backoff_seconds",
            "min_confidence",
            "max_input_chars",
            "cache_size",
            "json_mode",
            "enable_thinking",
            "commands",
        },
        "llm",
    )

    enabled = _as_bool(raw.get("enabled", False), "llm.enabled")
    base_url = str(raw.get("base_url") or "").strip()
    model = str(raw.get("model") or "").strip()
    if enabled:
        if not base_url.startswith(("http://", "https://")):
            raise ConfigError(
                "llm.base_url 必须以 http:// 或 https:// 开头"
            )
        if not model:
            raise ConfigError("llm.model 不能为空")

    chat_path = str(raw.get("chat_path") or "/v1/chat/completions").strip()
    if not chat_path:
        chat_path = "/v1/chat/completions"
    if not chat_path.startswith("/"):
        chat_path = "/" + chat_path

    commands_raw = raw.get("commands", [])
    if commands_raw is None:
        commands_raw = []
    if not isinstance(commands_raw, list):
        raise ConfigError("llm.commands 必须是数组")
    commands: list[IntentCommand] = []
    seen: set[str] = set()
    for index, item in enumerate(commands_raw):
        command = _parse_intent_command(item, f"llm.commands[{index}]")
        if command.name in seen:
            raise ConfigError(
                f"llm.commands 指令重复：{command.name!r}"
            )
        seen.add(command.name)
        commands.append(command)
    if enabled and not commands:
        raise ConfigError("llm.commands 至少需要一条指令")

    return LLMSettings(
        enabled=enabled,
        base_url=base_url,
        chat_path=chat_path,
        api_key=str(raw.get("api_key") or ""),
        model=model,
        temperature=_as_number(
            raw.get("temperature", 0.0), "llm.temperature", 0.0, 2.0
        ),
        max_tokens=_as_int(
            raw.get("max_tokens", 200), "llm.max_tokens", 1, 4096
        ),
        timeout_seconds=_as_number(
            raw.get("timeout_seconds", 4.0),
            "llm.timeout_seconds",
            0.5,
            30.0,
        ),
        retries=_as_int(raw.get("retries", 0), "llm.retries", 0, 3),
        retry_backoff_seconds=_as_number(
            raw.get("retry_backoff_seconds", 0.3),
            "llm.retry_backoff_seconds",
            0.0,
            5.0,
        ),
        min_confidence=_as_number(
            raw.get("min_confidence", 0.7),
            "llm.min_confidence",
            0.0,
            1.0,
        ),
        max_input_chars=_as_int(
            raw.get("max_input_chars", 500),
            "llm.max_input_chars",
            1,
            4000,
        ),
        cache_size=_as_int(
            raw.get("cache_size", 256), "llm.cache_size", 0, 10000
        ),
        json_mode=_as_bool(raw.get("json_mode", False), "llm.json_mode"),
        enable_thinking=_as_bool(
            raw.get("enable_thinking", False), "llm.enable_thinking"
        ),
        commands=tuple(commands),
    )
