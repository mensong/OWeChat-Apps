# -*- coding: utf-8 -*-
"""人格切换指令解析与全局人格状态。"""

from __future__ import annotations

from dataclasses import dataclass
import json
import logging
import os
from pathlib import Path
import re
import unicodedata

from .config import Persona

_LIST_COMMAND = re.compile(r"^机器人\s*列表$")
_SWITCH_COMMAND = re.compile(r"^切换\s*机器人(?:[\s\-—–_:：]*(.*))?$")
_QUOTES = "「」『』\"'“”‘’"


@dataclass(frozen=True)
class PersonaCommand:
    kind: str
    name: str = ""


def parse_command(text: str) -> PersonaCommand | None:
    """识别 `机器人列表` 和 `切换机器人-名称`，支持全角符号与空格。"""

    normalized = unicodedata.normalize("NFKC", text or "").strip()
    if not normalized:
        return None
    if _LIST_COMMAND.match(normalized):
        return PersonaCommand("list")
    match = _SWITCH_COMMAND.match(normalized)
    if match is None:
        return None
    return PersonaCommand("switch", _strip_name(match.group(1) or ""))


def _strip_name(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "").strip().strip(_QUOTES).strip()


class PersonaManager:
    def __init__(
        self,
        personas,
        default_persona: str,
        state_path: str | Path,
        logger: logging.Logger | None = None,
    ):
        if not personas:
            raise ValueError("至少需要一个人格")
        self.logger = logger or logging.getLogger(__name__)
        self._personas = tuple(personas)
        self._by_key = {p.name.casefold(): p for p in self._personas}
        self._default = self._resolve(default_persona) or self._personas[0]
        self._state_path = Path(state_path)
        self._current = self._load_current() or self._default

    @property
    def current(self) -> Persona:
        return self._current

    @property
    def default(self) -> Persona:
        return self._default

    @property
    def personas(self) -> tuple[Persona, ...]:
        return self._personas

    def find(self, name: str) -> Persona | None:
        return self._resolve(name)

    def switch(self, name: str) -> Persona | None:
        persona = self._resolve(name)
        if persona is None:
            return None
        if persona.name != self._current.name:
            self._current = persona
            self._save_current(persona)
        return persona

    def render_list(self) -> str:
        lines = [
            f"当前人格：{self._current.name}",
            "",
            f"可用人格（{len(self._personas)}）：",
        ]
        for index, persona in enumerate(self._personas, 1):
            mark = "（当前）" if persona.name == self._current.name else ""
            lines.append(f"{index}. {persona.name}{mark}：{persona.description}")
        lines.extend(["", "发送「切换机器人-人格名」可切换人格。"])
        return "\n".join(lines)

    def _resolve(self, name: str) -> Persona | None:
        key = _strip_name(name).casefold()
        if not key:
            return None
        return self._by_key.get(key)

    def _load_current(self) -> Persona | None:
        try:
            raw = self._state_path.read_text(encoding="utf-8-sig")
        except OSError:
            return None
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            self.logger.warning("人格状态文件不是合法 JSON：%s", self._state_path)
            return None
        saved = data.get("persona") if isinstance(data, dict) else None
        if not isinstance(saved, str) or not saved.strip():
            return None
        persona = self._resolve(saved)
        if persona is None:
            self.logger.warning("人格状态里的人格不存在，使用默认人格：%s", saved)
        return persona

    def _save_current(self, persona: Persona) -> None:
        payload = json.dumps({"persona": persona.name}, ensure_ascii=False) + "\n"
        try:
            self._state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._state_path.with_name(self._state_path.name + ".tmp")
            tmp.write_text(payload, encoding="utf-8", newline="\n")
            os.replace(tmp, self._state_path)
        except OSError:
            self.logger.exception("保存人格状态失败：%s", self._state_path)
