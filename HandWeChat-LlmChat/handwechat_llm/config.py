# -*- coding: utf-8 -*-
"""应用配置加载与校验。"""

from __future__ import annotations

from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
from typing import Any, Mapping


class ConfigError(ValueError):
    """配置不合法。"""


DEFAULT_SYSTEM_PROMPT = (
    "你是一个微信群里的 AI 助手。群友会 @你 向你提问。\n\n"
    "你会看到群里的聊天记录，包括没有 @ 你的消息；这些只是上下文，"
    "用来理解话题和人物，不需要逐条回应。\n\n"
    "要求：\n"
    "- 用中文回答，语气自然、简洁直接，避免客套和冗长铺垫。\n"
    "- 只回答被问到的内容；不确定的信息要说明不确定，不要编造。\n"
    "- 回答尽量控制在 300 字以内，除非对方明确要求详细展开。\n"
    "- 微信不渲染 Markdown，不要使用表格和加粗语法；需要分点时用「1. 2. 3.」。\n"
    "- 不要声称自己能查看图片、语音或群成员资料。"
)


DEFAULT_PERSONA_NAME = "默认人格"


@dataclass(frozen=True)
class GatewayConfig:
    url: str
    app_id: str
    token: str = ""
    reconnect_seconds: float = 3.0
    handshake_timeout: float = 10.0
    rules: tuple[dict, ...] | None = None


@dataclass(frozen=True)
class Persona:
    name: str
    description: str
    prompt: str


@dataclass(frozen=True)
class BotConfig:
    names: tuple[str, ...]
    system_prompt: str = DEFAULT_SYSTEM_PROMPT
    personas: tuple[Persona, ...] = ()
    default_persona: str = DEFAULT_PERSONA_NAME
    persona_state_path: Path = Path("data/persona_state.json")


@dataclass(frozen=True)
class LLMConfig:
    base_url: str
    model: str
    api_key: str = ""
    chat_path: str = "/v1/chat/completions"
    temperature: float = 0.7
    max_tokens: int = 1024
    timeout_seconds: float = 60.0
    retries: int = 1
    retry_backoff_seconds: float = 1.0
    enable_thinking: bool = False

    @property
    def endpoint(self) -> str:
        return self.base_url.rstrip("/") + "/" + self.chat_path.lstrip("/")


@dataclass(frozen=True)
class MemoryConfig:
    enabled: bool = False
    base_url: str = "http://127.0.0.1:8102"
    token: str = ""
    timeout_seconds: float = 1.0
    max_messages: int = 80
    max_chars: int = 6000
    include_summary: bool = True


@dataclass(frozen=True)
class ReplyConfig:
    max_chars: int = 1500
    error_reply: str = "抱歉，模型暂时不可用，请稍后再试。"
    empty_mention_reply: str = "在的，直接说需求就好。"
    mention_sender: bool = False
    prefix: str = "AI:"


@dataclass(frozen=True)
class RuntimeConfig:
    max_concurrency: int = 2
    min_confidence: float = 1.0
    dedupe_size: int = 256


@dataclass(frozen=True)
class LoggingConfig:
    dir: Path = Path("data/logs")
    file: str = "llm_app.log"
    level: str = "INFO"


@dataclass(frozen=True)
class AppConfig:
    gateway: GatewayConfig
    bot: BotConfig
    llm: LLMConfig
    memory: MemoryConfig
    reply: ReplyConfig
    runtime: RuntimeConfig
    logging: LoggingConfig
    base_dir: Path


def load_config(path: str | Path, env: Mapping[str, str] | None = None) -> AppConfig:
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
    return config_from_dict(data, config_path.parent, env)


def config_from_dict(
    data: Mapping[str, Any],
    base_dir: str | Path,
    env: Mapping[str, str] | None = None,
) -> AppConfig:
    base = Path(base_dir)
    environment = os.environ if env is None else env

    gateway_raw = _section(data, "gateway")
    bot_raw = _section(data, "bot")
    llm_raw = _section(data, "llm")
    memory_raw = _section(data, "memory")
    reply_raw = _section(data, "reply")
    runtime_raw = _section(data, "runtime")
    logging_raw = _section(data, "logging")

    names = _names(bot_raw)
    rules = _rules(gateway_raw.get("rules"))
    api_key = _string(llm_raw, "api_key", "")
    if environment.get("LLM_API_KEY"):
        api_key = environment["LLM_API_KEY"]

    gateway = GatewayConfig(
        url=_ws_url(gateway_raw),
        app_id=_required_string(gateway_raw, "app_id", "gateway.app_id"),
        token=_string(gateway_raw, "token", ""),
        reconnect_seconds=_number(gateway_raw, "reconnect_seconds", 3.0, minimum=0.5),
        handshake_timeout=_number(gateway_raw, "handshake_timeout", 10.0, minimum=1.0),
        rules=rules,
    )
    system_prompt = (
        _string(bot_raw, "system_prompt", DEFAULT_SYSTEM_PROMPT).strip()
        or DEFAULT_SYSTEM_PROMPT
    )
    personas, default_persona = _personas(bot_raw, system_prompt, base)
    bot = BotConfig(
        names=names,
        system_prompt=system_prompt,
        personas=personas,
        default_persona=default_persona,
        persona_state_path=_directory(
            bot_raw, "state_file", "data/persona_state.json", base
        ),
    )
    llm = LLMConfig(
        base_url=_http_url(llm_raw),
        model=_required_string(llm_raw, "model", "llm.model"),
        api_key=api_key,
        chat_path=_chat_path(llm_raw),
        temperature=_number(llm_raw, "temperature", 0.7, minimum=0.0, maximum=2.0),
        max_tokens=_integer(llm_raw, "max_tokens", 1024, minimum=1, maximum=32768),
        timeout_seconds=_number(
            llm_raw, "timeout_seconds", 60.0, minimum=1.0, maximum=600.0
        ),
        retries=_integer(llm_raw, "retries", 1, minimum=0, maximum=5),
        retry_backoff_seconds=_number(
            llm_raw, "retry_backoff_seconds", 1.0, minimum=0.0, maximum=30.0
        ),
        enable_thinking=_boolean(llm_raw, "enable_thinking", False),
    )
    memory = MemoryConfig(
        enabled=_boolean(memory_raw, "enabled", False),
        base_url=_string(
            memory_raw, "base_url", "http://127.0.0.1:8102"
        ).strip()
        or "http://127.0.0.1:8102",
        token=_string(memory_raw, "token", ""),
        timeout_seconds=_number(
            memory_raw, "timeout_seconds", 1.0, minimum=0.1, maximum=10.0
        ),
        max_messages=_integer(
            memory_raw, "max_messages", 80, minimum=1, maximum=500
        ),
        max_chars=_integer(
            memory_raw, "max_chars", 6000, minimum=200, maximum=50000
        ),
        include_summary=_boolean(memory_raw, "include_summary", True),
    )
    if memory.enabled and not memory.base_url.startswith(
        ("http://", "https://")
    ):
        raise ConfigError("memory.base_url 必须以 http:// 或 https:// 开头")
    reply = ReplyConfig(
        max_chars=_integer(reply_raw, "max_chars", 1500, minimum=50, maximum=4000),
        error_reply=_string(
            reply_raw, "error_reply", "抱歉，模型暂时不可用，请稍后再试。"
        ),
        empty_mention_reply=_string(
            reply_raw, "empty_mention_reply", "在的，直接说需求就好。"
        ),
        mention_sender=_boolean(reply_raw, "mention_sender", False),
        prefix=_string(reply_raw, "prefix", "AI:"),
    )
    runtime = RuntimeConfig(
        max_concurrency=_integer(
            runtime_raw, "max_concurrency", 2, minimum=1, maximum=16
        ),
        min_confidence=_number(
            runtime_raw, "min_confidence", 1.0, minimum=0.0, maximum=1.0
        ),
        dedupe_size=_integer(
            runtime_raw, "dedupe_size", 256, minimum=16, maximum=10000
        ),
    )
    log_config = LoggingConfig(
        dir=_directory(logging_raw, "dir", "data/logs", base),
        file=_string(logging_raw, "file", "llm_app.log").strip() or "llm_app.log",
        level=_log_level(logging_raw),
    )
    return AppConfig(
        gateway=gateway,
        bot=bot,
        llm=llm,
        memory=memory,
        reply=reply,
        runtime=runtime,
        logging=log_config,
        base_dir=base,
    )


def _section(data: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    value = data.get(key, {})
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ConfigError(f"{key} 必须是对象")
    return value


def _string(section: Mapping[str, Any], key: str, default: str) -> str:
    value = section.get(key, default)
    if value is None:
        return default
    if not isinstance(value, str):
        raise ConfigError(f"{key} 必须是字符串")
    return value


def _required_string(section: Mapping[str, Any], key: str, label: str) -> str:
    value = _string(section, key, "").strip()
    if not value:
        raise ConfigError(f"{label} 不能为空")
    return value


def _number(
    section: Mapping[str, Any],
    key: str,
    default: float,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
) -> float:
    value = section.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{key} 必须是数字")
    number = float(value)
    if minimum is not None and number < minimum:
        raise ConfigError(f"{key} 不能小于 {minimum}")
    if maximum is not None and number > maximum:
        raise ConfigError(f"{key} 不能大于 {maximum}")
    return number


def _integer(
    section: Mapping[str, Any],
    key: str,
    default: int,
    *,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int:
    value = section.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{key} 必须是整数")
    if minimum is not None and value < minimum:
        raise ConfigError(f"{key} 不能小于 {minimum}")
    if maximum is not None and value > maximum:
        raise ConfigError(f"{key} 不能大于 {maximum}")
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


def _personas(
    bot_raw: Mapping[str, Any], system_prompt: str, base: Path
) -> tuple[tuple[Persona, ...], str]:
    raw_dir = bot_raw.get("persona_dir")
    if raw_dir is None:
        persona_dir = base / "personas"
        explicit = False
    else:
        if not isinstance(raw_dir, str) or not raw_dir.strip():
            raise ConfigError("bot.persona_dir 必须是非空字符串")
        persona_dir = Path(raw_dir.strip()).expanduser()
        if not persona_dir.is_absolute():
            persona_dir = base / persona_dir
        explicit = True

    files = sorted(persona_dir.glob("*.md")) if persona_dir.is_dir() else []
    if not files:
        if explicit:
            raise ConfigError(f"bot.persona_dir 下没有找到人格文件：{persona_dir}")
        return (
            (Persona(DEFAULT_PERSONA_NAME, "", system_prompt),),
            DEFAULT_PERSONA_NAME,
        )

    personas: list[Persona] = []
    seen: set[str] = set()
    default_name = ""
    for path in files:
        persona, is_default = _read_persona(path)
        key = persona.name.casefold()
        if key in seen:
            raise ConfigError(f"人格名称重复：{persona.name}")
        seen.add(key)
        if is_default:
            if default_name:
                raise ConfigError(
                    "只能有一个人格标记 default: true："
                    f"{default_name} / {persona.name}"
                )
            default_name = persona.name
        personas.append(persona)
    return tuple(personas), default_name or personas[0].name


def _read_persona(path: Path) -> tuple[Persona, bool]:
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ConfigError(f"无法读取人格文件 {path}：{exc}") from exc

    lines = raw.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ConfigError(f"人格文件 {path.name} 缺少 --- 头部")
    meta: dict[str, str] = {}
    end = -1
    for index in range(1, len(lines)):
        line = lines[index].strip()
        if line == "---":
            end = index
            break
        if not line:
            continue
        if ":" not in line:
            raise ConfigError(f"人格文件 {path.name} 头部格式不正确：{line}")
        key, value = line.split(":", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key not in ("name", "description", "default"):
            raise ConfigError(f"人格文件 {path.name} 头部包含未知字段：{key}")
        meta[key] = value
    if end < 0:
        raise ConfigError(f"人格文件 {path.name} 头部缺少结束的 ---")

    name = meta.get("name", "").strip()
    description = meta.get("description", "").strip()
    if not name:
        raise ConfigError(f"人格文件 {path.name} 缺少 name")
    if not description:
        raise ConfigError(f"人格文件 {path.name} 缺少 description")
    default_flag = meta.get("default", "").strip().lower()
    if default_flag not in ("", "true", "false"):
        raise ConfigError(
            f"人格文件 {path.name} 的 default 必须是 true 或 false"
        )
    prompt = "\n".join(lines[end + 1 :]).strip()
    if not prompt:
        raise ConfigError(f"人格文件 {path.name} 的提示词为空")
    return (
        Persona(name=name, description=description, prompt=prompt),
        default_flag == "true",
    )


def _names(bot_raw: Mapping[str, Any]) -> tuple[str, ...]:
    raw = bot_raw.get("names")
    if not isinstance(raw, list) or not raw:
        raise ConfigError("bot.names 必须是非空数组")
    names: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            raise ConfigError("bot.names 里的每一项都必须是非空字符串")
        name = item.strip()
        if name not in names:
            names.append(name)
    return tuple(names)


def _rules(raw: Any) -> tuple[dict, ...] | None:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise ConfigError("gateway.rules 必须是数组")
    rules: list[dict] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ConfigError("gateway.rules 里的每一项都必须是对象")
        rules.append(dict(item))
    return tuple(rules)


def _ws_url(section: Mapping[str, Any]) -> str:
    url = _required_string(section, "url", "gateway.url")
    if not url.startswith(("ws://", "wss://")):
        raise ConfigError("gateway.url 必须以 ws:// 或 wss:// 开头")
    return url


def _http_url(section: Mapping[str, Any]) -> str:
    url = _required_string(section, "base_url", "llm.base_url")
    if not url.startswith(("http://", "https://")):
        raise ConfigError("llm.base_url 必须以 http:// 或 https:// 开头")
    return url


def _chat_path(section: Mapping[str, Any]) -> str:
    path = _string(section, "chat_path", "/v1/chat/completions").strip()
    if not path:
        return "/v1/chat/completions"
    return "/" + path.lstrip("/")


def _log_level(section: Mapping[str, Any]) -> str:
    level = _string(section, "level", "INFO").strip().upper()
    if not isinstance(logging.getLevelName(level), int):
        raise ConfigError(f"logging.level 不合法：{level}")
    return level
