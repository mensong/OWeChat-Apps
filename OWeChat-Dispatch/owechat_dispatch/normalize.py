# -*- coding: utf-8 -*-
"""指令归一引擎：纯函数，不依赖网关和网络。

处理分两层：

1. mention 层：识别前置 / 后置的 ``@用户名``，配置里的 bot 名字改写成
   ``@bot``，其他用户名原样保留；
2. command 层：把指令别名归一成标准指令。

两层独立配置，不需要为 ``@张三signin`` 这种组合写规则。
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import re
import unicodedata
from typing import Optional

from .glyph import GlyphDataError, load_glyph_confusions

_TRAILING_PUNCTUATION = "!！?？。.，,；;、~～…：:"
_EXTRA_RAW_LIMIT = 200
_SPACE_RE = re.compile(r"\s+")
_PREFIX_SEPARATOR_RE = re.compile(r"^(\S+)\s+(.*)$")

_MENTION_POSITIONS = ("prefix", "suffix")
_NO_SPACE_SPLIT_MODES = ("suffix", "bot_only", "off")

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


class ConfigError(ValueError):
    """配置不合法。"""


@dataclass(frozen=True)
class NormalizeOptions:
    """文本清洗与匹配选项。"""

    ignore_case: bool = True
    fullwidth_to_halfwidth: bool = True
    remove_all_spaces: bool = True
    strip_trailing_punctuation: bool = True
    ocr_confusions: tuple[tuple[str, tuple[str, ...]], ...] = ()
    glyph_confusions: tuple[tuple[str, tuple[str, ...]], ...] = ()
    keyword_replace: tuple[tuple[str, tuple[str, ...]], ...] = ()
    max_variants: int = 64

    def prepare(self, text: str) -> str:
        """清洗用于解析和输出的文本。"""

        value = (text or "").strip()
        if self.fullwidth_to_halfwidth:
            value = unicodedata.normalize("NFKC", value)
        value = value.strip()
        if self.strip_trailing_punctuation:
            value = value.rstrip(_TRAILING_PUNCTUATION).strip()
        return value

    def key(self, text: str) -> str:
        """生成用于别名匹配的键。"""

        value = (text or "").strip()
        if self.fullwidth_to_halfwidth:
            value = unicodedata.normalize("NFKC", value)
        if self.ignore_case:
            value = value.casefold()
        if self.remove_all_spaces:
            value = _SPACE_RE.sub("", value)
        else:
            value = _SPACE_RE.sub(" ", value).strip()
        return value

    def variants(self, text: str) -> tuple[str, ...]:
        """按手写 OCR 混淆表生成等价写法，包含原文。"""

        if not self.ocr_confusions:
            return (text,)
        results = [text]
        for source, targets in self.ocr_confusions:
            expanded = list(results)
            for item in results:
                if source not in item:
                    continue
                for target in targets:
                    expanded.append(item.replace(source, target))
            results = expanded
        return tuple(dict.fromkeys(results))

    def glyph_variants(
        self,
        texts: tuple[str, ...],
        lookup: dict[str, tuple[str, ...]],
    ) -> tuple[str, ...]:
        """按形近字表逐字生成变体，包含传入的写法，最多 ``max_variants`` 条。"""

        if not lookup:
            return ()
        results: list[str] = []
        seen: set[str] = set()
        for text in texts:
            for variant in _expand_glyph(text, lookup, self.max_variants):
                if variant in seen:
                    continue
                seen.add(variant)
                results.append(variant)
                if len(results) >= self.max_variants:
                    return tuple(results)
        return tuple(results)


@dataclass(frozen=True)
class MentionOptions:
    """``@用户名`` 的识别规则。"""

    positions: tuple[str, ...] = _MENTION_POSITIONS
    any_name: bool = True
    name_pattern: str = r"^[^\s@]{1,32}$"
    no_space_split: str = "suffix"
    min_command_length: int = 2
    protected_names: tuple[str, ...] = ()
    canonical_text: str = "@bot"
    canonical_name: str = "bot"
    bot_names: tuple[str, ...] = ()


@dataclass(frozen=True)
class CommandRule:
    """一个标准指令及其别名。"""

    canonical: str
    aliases: tuple[str, ...] = ()
    require_bot_mention: bool = False


@dataclass(frozen=True)
class NormalizeResult:
    """一次归一的结果。"""

    raw: str
    content: str
    changed: bool
    body: str = ""
    reason: str = ""
    command: Optional[str] = None
    alias: Optional[str] = None
    mention: Optional[str] = None
    addressed: bool = False
    addressed_to_bot: bool = False
    keyword_replaced: bool = False

    def to_extra(self) -> dict:
        raw = self.raw
        truncated = len(raw) > _EXTRA_RAW_LIMIT
        if truncated:
            raw = raw[:_EXTRA_RAW_LIMIT]
        payload = {
            "raw": raw,
            "command": self.command,
            "alias": self.alias,
            "mention": self.mention,
            "addressed": self.addressed,
            "addressed_to_bot": self.addressed_to_bot,
            "reason": self.reason,
        }
        if self.keyword_replaced:
            payload["keyword_replaced"] = True
        if truncated:
            payload["raw_truncated"] = True
        return payload


@dataclass(frozen=True)
class _Mention:
    name: str
    rest: str
    is_bot: bool
    display: str


class Normalizer:
    """把消息内容归一成标准指令。"""

    def __init__(
        self,
        options: NormalizeOptions,
        mention: MentionOptions,
        commands: list[CommandRule] | tuple[CommandRule, ...],
        regex_aliases: tuple[tuple[re.Pattern[str], CommandRule, str], ...] = (),
    ) -> None:
        self.options = options
        self.mention = mention
        self._rules = tuple(commands)
        self._warnings: list[str] = []
        self._glyph_lookup = dict(options.glyph_confusions)
        self._keyword_map: dict[str, str] = {}
        for canonical, variants in options.keyword_replace:
            for variant in variants:
                key = _keyword_key(
                    variant, options.fullwidth_to_halfwidth
                )
                self._keyword_map.setdefault(key, canonical)
        ordered = sorted(
            self._keyword_map, key=lambda item: (-len(item), item)
        )
        self._keyword_re = (
            re.compile(
                "|".join(re.escape(item) for item in ordered),
                re.IGNORECASE,
            )
            if ordered
            else None
        )
        self._lookup: dict[str, tuple[CommandRule, str]] = {}
        for rule in commands:
            self._register(rule.canonical, rule, rule.canonical)
            for alias in rule.aliases:
                self._register(alias, rule, alias)
        self._regex_aliases = tuple(regex_aliases)
        self._suffix_keys = tuple(
            sorted(self._lookup, key=lambda item: (-len(item), item))
        )

        bot_pairs = [(mention.canonical_name, mention.canonical_name)]
        bot_pairs.extend((name, name) for name in mention.bot_names)
        prepared_pairs = []
        for name, display in bot_pairs:
            prepared = options.prepare(name)
            if prepared:
                prepared_pairs.append((prepared, display))
        self._bot_prefixes = tuple(
            sorted(prepared_pairs, key=lambda item: (-len(item[0]), item[0]))
        )
        self._bot_keys = {options.key(name) for name, _ in prepared_pairs}
        self._bot_keys.discard("")
        self._canonical_key = options.key(mention.canonical_name)
        self._protected_keys = {
            options.key(name) for name in mention.protected_names
        }
        self._protected_keys.discard("")
        self._name_re = (
            re.compile(mention.name_pattern) if mention.name_pattern else None
        )

    @property
    def command_count(self) -> int:
        return len(self._rules)

    @property
    def alias_count(self) -> int:
        return len(self._lookup)

    @property
    def configured_alias_count(self) -> int:
        """配置声明的标准指令与别名数量，不含混淆变体。"""
        return sum(1 + len(rule.aliases) for rule in self._rules)

    @property
    def regex_alias_count(self) -> int:
        return len(self._regex_aliases)

    @property
    def warnings(self) -> tuple[str, ...]:
        """加载期产生的非致命告警，例如被跳过的形近变体冲突。"""
        return tuple(self._warnings)

    @classmethod
    def from_dict(cls, data: dict) -> "Normalizer":
        """从配置字典构建归一引擎，配置错误抛 :class:`ConfigError`。"""

        if not isinstance(data, dict):
            raise ConfigError("配置必须是对象")
        _check_unknown(data, _CONFIG_FIELDS, "配置")

        options_raw = _require_object(data.get("normalize"), "normalize")
        _check_unknown(
            options_raw,
            {
                "ignore_case",
                "fullwidth_to_halfwidth",
                "remove_all_spaces",
                "strip_trailing_punctuation",
                "ocr_confusions",
                "glyph_confusions",
            },
            "normalize",
        )
        glyph_confusions, glyph_max_variants = _parse_glyph_options(
            options_raw.get("glyph_confusions", {}),
            "normalize.glyph_confusions",
        )
        options = NormalizeOptions(
            ignore_case=_as_bool(
                options_raw.get("ignore_case", True), "normalize.ignore_case"
            ),
            fullwidth_to_halfwidth=_as_bool(
                options_raw.get("fullwidth_to_halfwidth", True),
                "normalize.fullwidth_to_halfwidth",
            ),
            remove_all_spaces=_as_bool(
                options_raw.get("remove_all_spaces", True),
                "normalize.remove_all_spaces",
            ),
            strip_trailing_punctuation=_as_bool(
                options_raw.get("strip_trailing_punctuation", True),
                "normalize.strip_trailing_punctuation",
            ),
            ocr_confusions=_as_confusions(
                options_raw.get("ocr_confusions", {}),
                "normalize.ocr_confusions",
            ),
            glyph_confusions=glyph_confusions,
            max_variants=glyph_max_variants,
        )
        keyword_replace = _parse_keyword_replace(
            options, data.get("keyword_replace")
        )
        if keyword_replace:
            options = replace(options, keyword_replace=keyword_replace)

        mention_raw = _require_object(data.get("mention"), "mention")
        _check_unknown(
            mention_raw,
            {
                "position",
                "any_name",
                "name_pattern",
                "no_space_split",
                "min_command_length",
                "protected_names",
            },
            "mention",
        )
        positions_raw = mention_raw.get("position", list(_MENTION_POSITIONS))
        if not isinstance(positions_raw, list) or not positions_raw:
            raise ConfigError("mention.position 必须是非空数组")
        positions: list[str] = []
        for item in positions_raw:
            if item not in _MENTION_POSITIONS:
                raise ConfigError(
                    f"mention.position 只支持 {_MENTION_POSITIONS}，收到 {item!r}"
                )
            if item not in positions:
                positions.append(item)

        no_space_split = str(
            mention_raw.get("no_space_split", "suffix")
        ).strip().lower()
        if no_space_split not in _NO_SPACE_SPLIT_MODES:
            raise ConfigError(
                f"mention.no_space_split 只支持 {_NO_SPACE_SPLIT_MODES}，"
                f"收到 {no_space_split!r}"
            )

        name_pattern = str(
            mention_raw.get("name_pattern", r"^[^\s@]{1,32}$")
        ).strip()
        if name_pattern:
            try:
                re.compile(name_pattern)
            except re.error as exc:
                raise ConfigError(
                    f"mention.name_pattern 不是合法正则：{exc}"
                ) from exc

        canonical_text = str(data.get("canonical_mention", "@bot")).strip()
        if not canonical_text.startswith("@") or len(canonical_text) < 2:
            raise ConfigError("canonical_mention 必须形如 @bot")
        canonical_name = canonical_text[1:].strip()
        if not canonical_name:
            raise ConfigError("canonical_mention 缺少名字")

        mention = MentionOptions(
            positions=tuple(positions),
            any_name=_as_bool(
                mention_raw.get("any_name", True), "mention.any_name"
            ),
            name_pattern=name_pattern,
            no_space_split=no_space_split,
            min_command_length=_as_int(
                mention_raw.get("min_command_length", 2),
                "mention.min_command_length",
                1,
            ),
            protected_names=tuple(
                _as_string_list(
                    mention_raw.get("protected_names", []),
                    "mention.protected_names",
                )
            ),
            canonical_text=canonical_text,
            canonical_name=canonical_name,
            bot_names=tuple(
                _as_string_list(data.get("bot_names", []), "bot_names")
            ),
        )

        commands_raw = _require_object(data.get("commands"), "commands")
        if not commands_raw:
            raise ConfigError("commands 至少需要配置一个指令")
        commands: list[CommandRule] = []
        seen_canonicals: set[str] = set()
        for canonical, value in commands_raw.items():
            canonical_value = str(canonical).strip()
            if not canonical_value:
                raise ConfigError("commands 的指令名不能为空")
            if canonical_value in seen_canonicals:
                raise ConfigError(f"指令重复：{canonical_value!r}")
            seen_canonicals.add(canonical_value)
            field = f"commands.{canonical_value}"
            if isinstance(value, list):
                aliases = _as_string_list(value, field)
                require_bot_mention = False
            elif isinstance(value, dict):
                _check_unknown(value, {"aliases", "require_bot_mention"}, field)
                aliases = _as_string_list(value.get("aliases", []), f"{field}.aliases")
                require_bot_mention = _as_bool(
                    value.get("require_bot_mention", False),
                    f"{field}.require_bot_mention",
                )
            else:
                raise ConfigError(f"{field} 必须是数组或对象")
            commands.append(
                CommandRule(
                    canonical=canonical_value,
                    aliases=tuple(aliases),
                    require_bot_mention=require_bot_mention,
                )
            )

        rules_by_canonical = {rule.canonical: rule for rule in commands}
        regex_raw = data.get("regex_aliases", [])
        if not isinstance(regex_raw, list):
            raise ConfigError("regex_aliases 必须是数组")
        regex_aliases: list[tuple[re.Pattern[str], CommandRule, str]] = []
        flags = re.IGNORECASE if options.ignore_case else 0
        for index, item in enumerate(regex_raw):
            field = f"regex_aliases[{index}]"
            item = _require_object(item, field)
            _check_unknown(item, {"canonical", "pattern"}, field)
            canonical = str(item.get("canonical") or "").strip()
            rule = rules_by_canonical.get(canonical)
            if rule is None:
                raise ConfigError(
                    f"{field}.canonical 未在 commands 中定义：{canonical!r}"
                )
            pattern_text = str(item.get("pattern") or "").strip()
            if not pattern_text:
                raise ConfigError(f"{field}.pattern 不能为空")
            try:
                pattern = re.compile(pattern_text, flags)
            except re.error as exc:
                raise ConfigError(
                    f"{field}.pattern 不是合法正则：{exc}"
                ) from exc
            regex_aliases.append((pattern, rule, pattern_text))

        return cls(options, mention, commands, tuple(regex_aliases))

    def replace_keywords(self, text: str) -> str:
        """按 ``keyword_replace`` 全局替换 OCR 误读片段。"""

        if self._keyword_re is None or not text:
            return text
        target = (
            unicodedata.normalize("NFKC", text)
            if self.options.fullwidth_to_halfwidth
            else text
        )
        replaced = self._keyword_re.sub(self._replace_keyword, target)
        return replaced if replaced != target else text

    def _replace_keyword(self, match: re.Match[str]) -> str:
        canonical = self._keyword_map.get(match.group(0).casefold())
        return canonical if canonical is not None else match.group(0)

    def normalize(self, text: str) -> NormalizeResult:
        """归一一条消息内容；无法识别时返回无改动结果。"""

        raw = text or ""
        replaced = self.replace_keywords(raw)
        keyword_replaced = replaced != raw
        cleaned = self.options.prepare(replaced)
        if not cleaned:
            return NormalizeResult(
                raw=raw,
                content=replaced,
                changed=keyword_replaced,
                reason="empty",
                keyword_replaced=keyword_replaced,
            )

        found = self._parse_mention(cleaned)
        if found is None:
            rule, alias = self._match_command(cleaned)
            if rule is None:
                return NormalizeResult(
                    raw=raw,
                    content=replaced,
                    changed=keyword_replaced,
                    body=cleaned,
                    reason="no-match",
                    keyword_replaced=keyword_replaced,
                )
            if rule.require_bot_mention:
                return NormalizeResult(
                    raw=raw,
                    content=replaced,
                    changed=keyword_replaced,
                    body=cleaned,
                    reason="require-mention",
                    command=rule.canonical,
                    alias=alias,
                    keyword_replaced=keyword_replaced,
                )
            content = rule.canonical
            return NormalizeResult(
                raw=raw,
                content=content,
                changed=content != raw,
                body=cleaned,
                reason="command",
                command=rule.canonical,
                alias=alias,
                keyword_replaced=keyword_replaced,
            )

        if not found.rest:
            if found.is_bot:
                content = self.mention.canonical_text
                return NormalizeResult(
                    raw=raw,
                    content=content,
                    changed=content != raw,
                    reason="mention-only",
                    mention=found.name,
                    addressed=True,
                    addressed_to_bot=True,
                    keyword_replaced=keyword_replaced,
                )
            return NormalizeResult(
                raw=raw,
                content=replaced,
                changed=keyword_replaced,
                reason="mention-only",
                mention=found.name,
                addressed=True,
                keyword_replaced=keyword_replaced,
            )

        rule, alias = self._match_command(found.rest)
        if rule is None:
            if found.is_bot:
                content = f"{self.mention.canonical_text} {found.rest}"
                return NormalizeResult(
                    raw=raw,
                    content=content,
                    changed=content != raw,
                    body=found.rest,
                    reason="mention-only",
                    mention=found.name,
                    addressed=True,
                    addressed_to_bot=True,
                    keyword_replaced=keyword_replaced,
                )
            return NormalizeResult(
                raw=raw,
                content=replaced,
                changed=keyword_replaced,
                body=found.rest,
                reason="command-unknown",
                mention=found.name,
                addressed=True,
                keyword_replaced=keyword_replaced,
            )

        if rule.require_bot_mention and not found.is_bot:
            return NormalizeResult(
                raw=raw,
                content=replaced,
                changed=keyword_replaced,
                body=found.rest,
                reason="require-bot-mention",
                command=rule.canonical,
                alias=alias,
                mention=found.name,
                addressed=True,
                keyword_replaced=keyword_replaced,
            )

        content = f"@{found.display} {rule.canonical}"
        return NormalizeResult(
            raw=raw,
            content=content,
            changed=content != raw,
            body=found.rest,
            reason="command",
            command=rule.canonical,
            alias=alias,
            mention=found.name,
            addressed=True,
            addressed_to_bot=found.is_bot,
            keyword_replaced=keyword_replaced,
        )

    def _register(self, alias: str, rule: CommandRule, alias_text: str) -> None:
        prepared = self.options.prepare(alias)
        key = self.options.key(prepared)
        if not key:
            raise ConfigError(f"指令别名不能为空：{alias!r}")
        variants = self.options.variants(prepared)
        for variant in variants:
            self._register_key(
                self.options.key(variant), rule, alias_text, strict=True
            )
        remaining = self.options.max_variants - len(variants)
        if remaining <= 0 or not self._glyph_lookup:
            return
        manual_keys = {self.options.key(variant) for variant in variants}
        added = 0
        for variant in self.options.glyph_variants(variants, self._glyph_lookup):
            variant_key = self.options.key(variant)
            if not variant_key or variant_key in manual_keys:
                continue
            manual_keys.add(variant_key)
            self._register_key(variant_key, rule, alias_text, strict=False)
            added += 1
            if added >= remaining:
                break

    def _register_key(
        self, key: str, rule: CommandRule, alias_text: str, *, strict: bool
    ) -> None:
        existing = self._lookup.get(key)
        if existing is not None:
            if existing[0].canonical != rule.canonical:
                message = (
                    f"别名冲突：{alias_text!r} 同时映射到 "
                    f"{existing[0].canonical!r} 和 {rule.canonical!r}"
                )
                if strict:
                    raise ConfigError(message)
                self._warnings.append(
                    f"形近变体冲突，已忽略：{alias_text!r} 的变体 {key!r} "
                    f"已映射到 {existing[0].canonical!r}，跳过 {rule.canonical!r}"
                )
            return
        self._lookup[key] = (rule, alias_text)

    def _parse_mention(self, text: str) -> Optional[_Mention]:
        if "prefix" in self.mention.positions and text.startswith("@"):
            return self._parse_prefix(text)
        if "suffix" in self.mention.positions:
            return self._parse_suffix(text)
        return None

    def _parse_prefix(self, text: str) -> Optional[_Mention]:
        body = text[1:].lstrip()
        if not body:
            return None
        match = _PREFIX_SEPARATOR_RE.match(body)
        if match:
            name = match.group(1)
            rest = match.group(2).strip()
        else:
            name, rest = self._split_no_space(body)
        return self._make_mention(name, rest)

    def _parse_suffix(self, text: str) -> Optional[_Mention]:
        index = text.rfind("@")
        if index <= 0:
            return None
        name = text[index + 1 :].strip()
        if not name or _SPACE_RE.search(name):
            return None
        rest = text[:index].strip()
        return self._make_mention(name, rest)

    def _make_mention(self, name: str, rest: str) -> Optional[_Mention]:
        name = (name or "").strip()
        if not name:
            return None
        is_bot = self._is_bot(name)
        if not self._valid_name(name, is_bot):
            return None
        display = self.mention.canonical_name if is_bot else name
        return _Mention(name=name, rest=rest, is_bot=is_bot, display=display)

    def _split_no_space(self, body: str) -> tuple[str, str]:
        if self.options.key(body) in self._protected_keys:
            return body, ""
        for prefix, _display in self._bot_prefixes:
            remainder = self._strip_prefix(body, prefix)
            if remainder is not None:
                return prefix, remainder
        if self.mention.no_space_split in ("off", "bot_only"):
            return body, ""

        body_key = self.options.key(body)
        for command_key in self._suffix_keys:
            if len(command_key) < self.mention.min_command_length:
                continue
            if len(command_key) >= len(body_key):
                continue
            if not body_key.endswith(command_key):
                continue
            split_at = self._find_suffix_split(body, command_key)
            if split_at is None:
                continue
            name = body[:split_at].rstrip()
            if not name:
                continue
            return name, body[split_at:].strip()
        return body, ""

    def _strip_prefix(self, body: str, prefix: str) -> Optional[str]:
        if not prefix:
            return None
        if self.options.ignore_case:
            if not body.casefold().startswith(prefix.casefold()):
                return None
        elif not body.startswith(prefix):
            return None
        return body[len(prefix) :].strip()

    def _find_suffix_split(self, body: str, command_key: str) -> Optional[int]:
        for index in range(len(body) - 1, 0, -1):
            if self.options.key(body[index:]) == command_key:
                return index
        return None

    def _is_bot(self, name: str) -> bool:
        key = self.options.key(name)
        return key == self._canonical_key or key in self._bot_keys

    def _valid_name(self, name: str, is_bot: bool) -> bool:
        if is_bot:
            return True
        if not self.mention.any_name:
            return False
        if self._name_re is not None and not self._name_re.fullmatch(name):
            return False
        return True

    def _match_command(
        self, text: str
    ) -> tuple[Optional[CommandRule], Optional[str]]:
        prepared = self.options.prepare(text)
        if not prepared:
            return None, None
        hit = self._lookup.get(self.options.key(prepared))
        if hit is not None:
            return hit

        compact = _SPACE_RE.sub("", prepared)
        if not self.options.remove_all_spaces and compact != prepared:
            hit = self._lookup.get(self.options.key(compact))
            if hit is not None:
                return hit

        for pattern, rule, pattern_text in self._regex_aliases:
            if pattern.fullmatch(prepared):
                return rule, pattern_text
            if compact != prepared and pattern.fullmatch(compact):
                return rule, pattern_text
        return None, None


def _expand_glyph(
    text: str, lookup: dict[str, tuple[str, ...]], limit: int
) -> list[str]:
    results = [text]
    for index, char in enumerate(text):
        targets = lookup.get(char)
        if not targets:
            continue
        expanded = list(results)
        for item in results:
            for target in targets:
                expanded.append(item[:index] + target + item[index + 1 :])
        results = expanded[:limit]
    return results


def _require_object(value, field: str) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ConfigError(f"{field} 必须是对象")
    return value


def _check_unknown(data: dict, allowed: set[str], field: str) -> None:
    unknown = sorted(set(data) - allowed)
    if unknown:
        raise ConfigError(f"{field} 存在未知字段：{', '.join(unknown)}")


def _as_bool(value, field: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(f"{field} 必须是布尔值")
    return value


def _as_string_list(value, field: str) -> list[str]:
    if not isinstance(value, list) or not all(
        isinstance(item, str) for item in value
    ):
        raise ConfigError(f"{field} 必须是字符串数组")
    return [item for item in (text.strip() for text in value) if item]


def _as_int(value, field: str, minimum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{field} 必须是整数")
    if value < minimum:
        raise ConfigError(f"{field} 不能小于 {minimum}")
    return value


def _as_confusions(value, field: str) -> tuple[tuple[str, tuple[str, ...]], ...]:
    if value is None:
        return ()
    if not isinstance(value, dict):
        raise ConfigError(f"{field} 必须是对象")
    confusions: list[tuple[str, tuple[str, ...]]] = []
    for source, targets in value.items():
        source_text = str(source).strip()
        if not source_text:
            raise ConfigError(f"{field} 的键不能为空")
        if not isinstance(targets, list) or not all(
            isinstance(item, str) for item in targets
        ):
            raise ConfigError(f"{field}.{source_text} 必须是字符串数组")
        cleaned = tuple(
            item for item in (text.strip() for text in targets) if item
        )
        if not cleaned:
            raise ConfigError(f"{field}.{source_text} 不能为空")
        confusions.append((source_text, cleaned))
    return tuple(confusions)


def _keyword_key(value: str, fullwidth: bool) -> str:
    if fullwidth:
        value = unicodedata.normalize("NFKC", value)
    return value.casefold()


def _parse_keyword_replace(
    options: NormalizeOptions, value
) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """解析 ``keyword_replace``：正确写法 -> OCR 误读变体列表。"""

    if value is None:
        return ()
    if not isinstance(value, dict):
        raise ConfigError("keyword_replace 必须是对象")

    fullwidth = options.fullwidth_to_halfwidth
    owners: dict[str, str] = {}
    replacements: list[tuple[str, tuple[str, ...]]] = []
    for canonical_raw, variants_raw in value.items():
        canonical = str(canonical_raw).strip()
        if not canonical:
            raise ConfigError("keyword_replace 的正确名不能为空")
        canonical_key = _keyword_key(canonical, fullwidth)
        _claim_keyword(owners, canonical_key, canonical)
        if not isinstance(variants_raw, list) or not all(
            isinstance(item, str) for item in variants_raw
        ):
            raise ConfigError(
                f"keyword_replace.{canonical} 必须是字符串数组"
            )
        variants: list[str] = []
        for variant_raw in variants_raw:
            variant = variant_raw.strip()
            if not variant:
                raise ConfigError(
                    f"keyword_replace.{canonical} 的变体不能为空"
                )
            variant_key = _keyword_key(variant, fullwidth)
            if variant_key == canonical_key:
                raise ConfigError(
                    f"keyword_replace.{canonical} 的变体不能与正确名相同"
                )
            if variant_key in canonical_key:
                raise ConfigError(
                    f"keyword_replace.{canonical} 的变体不能是正确名的一部分"
                )
            _claim_keyword(owners, variant_key, canonical)
            variants.append(variant)
        replacements.append((canonical, tuple(variants)))
    return tuple(replacements)


def _claim_keyword(owners: dict[str, str], key: str, canonical: str) -> None:
    existing = owners.get(key)
    if existing is not None and existing != canonical:
        raise ConfigError(
            f"keyword_replace 中 {key!r} 同时映射到 {existing!r} 和 {canonical!r}"
        )
    owners[key] = canonical


def _parse_glyph_options(
    value, field: str
) -> tuple[tuple[tuple[str, tuple[str, ...]], ...], int]:
    if value is None:
        value = {}
    if not isinstance(value, dict):
        raise ConfigError(f"{field} 必须是对象")
    _check_unknown(
        value,
        {"enabled", "min_score", "max_targets", "max_variants", "data_path"},
        field,
    )
    enabled = _as_bool(value.get("enabled", True), f"{field}.enabled")
    min_score = _as_float(
        value.get("min_score", 0.87), f"{field}.min_score", 0.0, 1.0
    )
    max_targets = _as_int(
        value.get("max_targets", 3), f"{field}.max_targets", 1
    )
    max_variants = _as_int(
        value.get("max_variants", 64), f"{field}.max_variants", 1
    )
    data_path = str(value.get("data_path") or "").strip()
    if not enabled:
        return (), max_variants
    try:
        confusions = load_glyph_confusions(
            data_path or None, min_score, max_targets
        )
    except GlyphDataError as exc:
        raise ConfigError(f"{field} 不可用：{exc}") from exc
    return confusions, max_variants


def _as_float(value, field: str, minimum: float, maximum: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{field} 必须是数字")
    number = float(value)
    if number < minimum or number > maximum:
        raise ConfigError(f"{field} 必须在 {minimum} 到 {maximum} 之间")
    return number
