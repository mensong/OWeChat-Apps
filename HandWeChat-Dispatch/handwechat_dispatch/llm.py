# -*- coding: utf-8 -*-
"""大模型意图归一：把口语化指令转成标准指令。

只在本地规则未命中、且消息 @ 了机器人时调用。模型只负责
「选指令 + 抽槽位」，最终文本由配置模板渲染，模型输出不会
直接写进消息；任何失败都按原样放行处理。
"""

from __future__ import annotations

import asyncio
import ast
import json
import logging
import re
import time
import unicodedata
from collections import OrderedDict
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Optional

import httpx

_PROMPT_HEADER = """\
你是微信群机器人的指令归一器。用户消息已经 @ 了机器人，你只判断这条消息是不是在要求机器人执行下面某个指令。

规则：
- 只输出一个 JSON 对象，不要输出 Markdown、解释或任何多余文字。
- 必须是严格 JSON：键和字符串都用双引号，不要用单引号、注释或尾逗号。
- 命中时输出：{"matched": true, "command": "指令名", "confidence": 0.0到1.0, "slots": {"槽位名": "值"}}
- 不命中时输出：{"matched": false}
- 普通聊天、提问、吐槽、与指令无关的内容一律不命中；拿不准就不要匹配。
- 不要编造槽位；用户没说的内容不要补。
- 时间统一改写成机器人能识别的格式：HH:MM；明天用「明天HH:MM」；带日期用「YYYY-MM-DD HH:MM」；周期提醒用点分隔的 cron 表达式。
- 用户消息开头给出了当前时间。相对时间必须据此换算成带日期的「YYYY-MM-DD HH:MM」，跨天时日期要正确；不要把「N小时后」「N分钟之后」「过N个钟头」「一个半小时后」这类说法原样输出。
- 槽位值不要包含 @机器人、引号或换行。
- 如果消息里有「他/她/这个/刚才/再来一次」等指代，可以参考给出的最近聊天记录理解，但只处理当前消息。

可用指令："""

_CLOCK_SEP_RE = re.compile(r"^(\d{1,2})\s*[.:：]\s*(\d{1,2})$")
_HOUR_MIN_RE = re.compile(r"^(\d{1,2})\s*(?:点|时)\s*(半|\d{1,2}\s*分?)?$")
_RELATIVE_DAY_RE = re.compile(r"^(今天|明天|后天)\s*(.+)$")
_BARE_KEY_RE = re.compile(r"([{,]\s*)([A-Za-z_][A-Za-z0-9_]*)(\s*:)")
_SPACE_RE = re.compile(r"\s+")
_OUTPUT_LIMIT = 500
_SLOT_LIMIT = 200


class LLMError(RuntimeError):
    """模型调用或解析失败。"""


@dataclass(frozen=True)
class IntentSlot:
    """指令的一个槽位。"""

    name: str
    description: str = ""
    required: bool = True


@dataclass(frozen=True)
class IntentCommand:
    """配置里的一条标准指令。"""

    name: str
    template: str
    description: str = ""
    slots: tuple[IntentSlot, ...] = ()
    examples: tuple[str, ...] = ()


@dataclass(frozen=True)
class LLMSettings:
    """模型连接参数与归一规则。"""

    enabled: bool = False
    base_url: str = ""
    chat_path: str = "/v1/chat/completions"
    api_key: str = ""
    model: str = ""
    temperature: float = 0.0
    max_tokens: int = 200
    timeout_seconds: float = 4.0
    retries: int = 0
    retry_backoff_seconds: float = 0.3
    min_confidence: float = 0.7
    max_input_chars: int = 500
    cache_size: int = 256
    json_mode: bool = False
    enable_thinking: bool = False
    commands: tuple[IntentCommand, ...] = ()

    @property
    def endpoint(self) -> str:
        return self.base_url.rstrip("/") + "/" + self.chat_path.lstrip("/")


@dataclass(frozen=True)
class LLMRewrite:
    """一次成功的模型归一。"""

    content: str
    command: str
    confidence: float
    latency_ms: int
    cached: bool = False

    def to_extra(self) -> dict:
        return {
            "command": self.command,
            "confidence": round(self.confidence, 3),
            "latency_ms": self.latency_ms,
            "cached": self.cached,
        }


class LLMNormalizer:
    """把消息正文交给模型，返回标准指令；不相关时返回 None。"""

    def __init__(
        self,
        settings: LLMSettings,
        logger: Optional[logging.Logger] = None,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ) -> None:
        self.settings = settings
        self.logger = logger or logging.getLogger("handwechat_dispatch")
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(settings.timeout_seconds),
            transport=transport,
        )
        self._commands = {command.name: command for command in settings.commands}
        self._system_prompt = _build_system_prompt(settings)
        self._cache: OrderedDict[str, Optional[LLMRewrite]] = OrderedDict()

    async def close(self) -> None:
        await self._client.aclose()

    async def rewrite(
        self, text: str, *, context: str = ""
    ) -> Optional[LLMRewrite]:
        """归一一条正文；不需要归一、失败或低置信度时返回 None。"""

        settings = self.settings
        if not settings.enabled:
            return None
        value = (text or "").strip()
        if not value or len(value) > settings.max_input_chars:
            return None

        context = (context or "").strip()
        cache_key = value if not context else f"{value}\n--\n{context}"
        if cache_key in self._cache:
            cached = self._cache.pop(cache_key)
            self._cache[cache_key] = cached
            if cached is None:
                return None
            self.logger.info(
                "LLM 归一命中缓存 %r -> %r（command=%s）",
                value,
                cached.content,
                cached.command,
            )
            return replace(cached, latency_ms=0, cached=True)

        started = time.monotonic()
        raw = await self._complete(value, context)
        rewrite = self._parse_response(raw)
        latency_ms = int((time.monotonic() - started) * 1000)
        if rewrite is not None:
            rewrite = replace(rewrite, latency_ms=latency_ms)
        if self._cacheable(rewrite):
            self._cache_put(cache_key, rewrite)

        if rewrite is None:
            self.logger.info(
                "LLM 判定不相关 %r（耗时 %dms）", value, latency_ms
            )
            return None
        self.logger.info(
            "LLM 归一 %r -> %r（command=%s confidence=%.2f 耗时 %dms）",
            value,
            rewrite.content,
            rewrite.command,
            rewrite.confidence,
            latency_ms,
        )
        return rewrite

    async def _complete(self, text: str, context: str = "") -> str:
        settings = self.settings
        headers = {"Content-Type": "application/json"}
        if settings.api_key:
            headers["Authorization"] = f"Bearer {settings.api_key}"
        payload = {
            "model": settings.model,
            "messages": [
                {"role": "system", "content": self._system_prompt},
                {
                    "role": "user",
                    "content": _build_user_message(text, context),
                },
            ],
            "temperature": settings.temperature,
            "max_tokens": settings.max_tokens,
            "stream": False,
            "chat_template_kwargs": {
                "enable_thinking": settings.enable_thinking
            },
        }
        if settings.json_mode:
            payload["response_format"] = {"type": "json_object"}

        attempts = settings.retries + 1
        last_error: Optional[Exception] = None
        for attempt in range(attempts):
            retryable = False
            try:
                response = await self._client.post(
                    settings.endpoint, headers=headers, json=payload
                )
                if response.status_code == 429 or response.status_code >= 500:
                    retryable = True
                    last_error = LLMError(
                        f"HTTP {response.status_code}: {response.text[:200]}"
                    )
                elif response.status_code >= 400:
                    last_error = LLMError(
                        f"HTTP {response.status_code}: {response.text[:200]}"
                    )
                else:
                    try:
                        data = response.json()
                    except ValueError as exc:
                        retryable = True
                        raise LLMError(
                            f"响应不是 JSON：{response.text[:200]}"
                        ) from exc
                    return _extract_content(data)
            except httpx.HTTPError as exc:
                retryable = True
                last_error = LLMError(f"模型请求失败：{exc}")

            if attempt + 1 < attempts and retryable:
                delay = settings.retry_backoff_seconds * (attempt + 1)
                self.logger.warning(
                    "LLM 请求失败（第 %d 次）：%s；%.1fs 后重试",
                    attempt + 1,
                    last_error,
                    delay,
                )
                if delay > 0:
                    await asyncio.sleep(delay)
                continue
            break

        raise LLMError(str(last_error) if last_error else "模型请求失败")

    def _parse_response(self, raw: str) -> Optional[LLMRewrite]:
        payload = _loads_object(raw)
        matched = payload.get("matched")
        if matched is False:
            return None
        if matched is not True:
            raise LLMError(f"模型输出缺少 matched：{raw[:200]}")

        name = str(payload.get("command") or "").strip()
        command = self._commands.get(name)
        if command is None:
            raise LLMError(f"模型选择了未配置的指令：{name!r}")

        try:
            confidence = float(payload.get("confidence"))
        except (TypeError, ValueError) as exc:
            raise LLMError(f"confidence 不合法：{payload.get('confidence')!r}") from exc
        if not 0.0 <= confidence <= 1.0:
            raise LLMError(f"confidence 超出范围：{confidence}")
        if confidence < self.settings.min_confidence:
            self.logger.info(
                "LLM 置信度不足，原样放行：%s < %.2f",
                confidence,
                self.settings.min_confidence,
            )
            return None

        slots_raw = payload.get("slots")
        if slots_raw is None:
            slots_raw = {}
        if not isinstance(slots_raw, dict):
            raise LLMError("slots 不是对象")

        values: dict[str, str] = {}
        for slot in command.slots:
            value = slots_raw.get(slot.name, "")
            if value is None:
                value = ""
            elif not isinstance(value, str):
                value = str(value)
            value = _clean_slot(value)
            if slot.name.lower() == "time":
                value = _canonicalize_time(value)
            if slot.required and not value:
                raise LLMError(f"槽位 {slot.name} 为空")
            values[slot.name] = value

        content = _render(command, values)
        return LLMRewrite(
            content=content,
            command=command.name,
            confidence=confidence,
            latency_ms=0,
        )

    def _cacheable(self, rewrite: Optional[LLMRewrite]) -> bool:
        """含时间槽位的结果依赖当前时间，缓存后复用会变成过期时间。"""

        if rewrite is None:
            return True
        command = self._commands.get(rewrite.command)
        if command is None:
            return True
        return not any(slot.name.lower() == "time" for slot in command.slots)

    def _cache_put(self, text: str, value: Optional[LLMRewrite]) -> None:
        size = self.settings.cache_size
        if size <= 0:
            return
        self._cache[text] = value
        while len(self._cache) > size:
            self._cache.popitem(last=False)


def _build_system_prompt(settings: LLMSettings) -> str:
    lines = [_PROMPT_HEADER]
    for index, command in enumerate(settings.commands, 1):
        title = f"{index}. {command.name}"
        if command.description:
            title += f"：{command.description}"
        lines.append(title)
        for slot in command.slots:
            mark = "必填" if slot.required else "可选"
            detail = f"（{mark}）"
            if slot.description:
                detail += f"：{slot.description}"
            lines.append(f"   槽位 {slot.name}{detail}")
        if command.examples:
            lines.append("   示例：")
            for example in command.examples:
                lines.append(f"   - {example}")
    return "\n".join(lines)


def _build_user_message(text: str, context: str = "") -> str:
    now = datetime.now().replace(microsecond=0)
    parts = [f"当前时间：{now:%Y-%m-%d %H:%M}"]
    parts.append(_duration_examples(now))
    context = (context or "").strip()
    if context:
        parts.append(
            "【最近聊天记录，仅用于理解指代，不要直接回复】\n" + context
        )
    parts.append(f"用户消息：{text}")
    return "\n\n".join(parts)


def _duration_examples(now: datetime) -> str:
    """按当前时间给出相对时间的换算示例，减少模型心算偏差。"""

    samples = (
        ("6小时后", timedelta(hours=6)),
        ("半小时后", timedelta(minutes=30)),
        ("一个半小时后", timedelta(minutes=90)),
    )
    rendered = "；".join(
        f"「{label}」= {now + delta:%Y-%m-%d %H:%M}" for label, delta in samples
    )
    return f"相对时间换算示例：{rendered}"


def _loads_object(raw: str) -> dict:
    value = (raw or "").strip()
    if value.startswith("```"):
        value = value.strip("`")
        if value.lower().startswith("json"):
            value = value[4:]
        value = value.strip()
    start = value.find("{")
    end = value.rfind("}")
    if start < 0 or end < start:
        raise LLMError(f"模型输出不是 JSON：{raw[:200]}")
    snippet = value[start : end + 1]
    try:
        data = json.loads(snippet)
    except json.JSONDecodeError as exc:
        data = _literal_fallback(snippet)
        if data is None:
            raise LLMError(
                f"模型输出不是合法 JSON：{exc}；原文：{snippet[:300]}"
            ) from exc
    if not isinstance(data, dict):
        raise LLMError("模型输出不是 JSON 对象")
    return data


def _literal_fallback(text: str) -> Optional[dict]:
    """兼容单引号、裸键名、Python 字面量等常见偏差。"""

    normalized = _BARE_KEY_RE.sub(r'\1"\2"\3', text)
    normalized = re.sub(r"\btrue\b", "True", normalized)
    normalized = re.sub(r"\bfalse\b", "False", normalized)
    normalized = re.sub(r"\bnull\b", "None", normalized)
    try:
        data = ast.literal_eval(normalized)
    except (ValueError, SyntaxError):
        return None
    return data if isinstance(data, dict) else None


def _clean_slot(value: str) -> str:
    text = unicodedata.normalize("NFKC", value or "")
    text = text.replace("\r", " ").replace("\n", " ")
    text = _SPACE_RE.sub(" ", text).strip().strip('"\'')
    return text[:_SLOT_LIMIT]


def _canonicalize_time(value: str) -> str:
    text = (value or "").strip()
    if not text:
        return text

    relative = _RELATIVE_DAY_RE.match(text)
    if relative is not None:
        rest = _canonicalize_time(relative.group(2))
        return f"{relative.group(1)}{rest}" if rest else text

    clock = _CLOCK_SEP_RE.match(text)
    if clock is not None:
        hour = int(clock.group(1))
        minute = int(clock.group(2))
        if hour <= 23 and minute <= 59:
            return f"{hour}:{minute:02d}"
        return text

    hour_min = _HOUR_MIN_RE.match(text)
    if hour_min is not None:
        hour = int(hour_min.group(1))
        raw_minute = (hour_min.group(2) or "").strip()
        if raw_minute in ("", "整"):
            minute = 0
        elif raw_minute == "半":
            minute = 30
        else:
            minute = int(re.sub(r"\D", "", raw_minute) or 0)
        if hour <= 23 and minute <= 59:
            return f"{hour}:{minute:02d}"
    return text


def _render(command: IntentCommand, values: dict[str, str]) -> str:
    try:
        content = command.template.format(**values)
    except (KeyError, IndexError, ValueError) as exc:
        raise LLMError(f"模板渲染失败：{exc}") from exc
    content = unicodedata.normalize("NFKC", content)
    content = content.replace("\r", " ").replace("\n", " ")
    content = _SPACE_RE.sub(" ", content).strip()
    if not content:
        raise LLMError("模板渲染结果为空")
    return content[:_OUTPUT_LIMIT]


def _extract_content(data) -> str:
    if isinstance(data, dict) and data.get("error"):
        raise LLMError(f"模型返回错误：{data['error']}")
    choices = data.get("choices") if isinstance(data, dict) else None
    if not isinstance(choices, list) or not choices:
        raise LLMError("模型响应缺少 choices")
    first = choices[0]
    message = first.get("message") if isinstance(first, dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                parts.append(part["text"])
            elif isinstance(part, str):
                parts.append(part)
        content = "".join(parts)
    if not isinstance(content, str):
        raise LLMError("模型响应 content 不是字符串")
    return content
