# -*- coding: utf-8 -*-
"""提醒指令解析与登记：微信 offer 与 Web 管理界面共用。"""

from __future__ import annotations

import logging
import re
import unicodedata
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta

from handwechat_gateway_sdk import Decision, Offer, ResponseItem

from .models import Reminder
from .scheduler import with_mention
from .store import ReminderStore
from .time_parser import cron_min_interval, is_cron, make_cron, parse_once

log = logging.getLogger("reminder.handler")

EMPTY_TIME_REPLY = "提醒时间不能为空。"
BAD_TIME_REPLY = (
    "提醒时间格式不正确。支持如 12:30、2026-11-18 12:30、明天12:30、6小时后 "
    "或 cron 表达式（字段用 . 分隔，如 30.12.*.*.*）。"
)
REGISTER_FAILED_REPLY = "登记失败，请稍后再试。"
UNKNOWN_CHAT_REPLY = "暂时无法识别当前会话，请先切换到聊天窗口后再登记。"
CRON_INTERVAL_REPLY = "cron 提醒间隔不能小于 {minutes} 分钟，请调整表达式。"
LIST_HEADER = "[@{sender}]的提醒："
EMPTY_LIST_REPLY = "[@{sender}] 你还没有提醒。"
LIST_MAX_ITEMS = 20
ELLIPSIS = "…"
MAX_RESPONSE_TEXT = 2000

_DOTTED_CLOCK = re.compile(r"^(\d{1,2})\s*\.\s*(\d{1,2})$")

_CLOCK = (
    r"(?:\d{1,2}[:：.]\d{1,2}(?::\d{2})?"
    r"|\d{1,2}\s*[点时]\s*(?:半|\d{1,2}\s*分?|整)?\s*钟?)"
)
_DATE = r"\d{4}[-/.]\d{1,2}[-/.]\d{1,2}"
_RELATIVE = rf"(?:今天|明天|后天)\s*{_CLOCK}"
_DURATION = (
    r"(?:半\s*个?\s*(?:小时|钟头|天)"
    r"|(?:\d{1,4}\s*个?\s*(?:秒钟|秒|分钟|分|小时|钟头|天|周|星期|礼拜)){1,4})"
    r"\s*(?:以后|之后|后)"
)
_TIME_SHAPE = rf"(?:{_DATE}(?:\s*{_CLOCK})?|{_RELATIVE}|{_CLOCK}|{_DURATION})"
_LEADING_TIME = re.compile(rf"^{_TIME_SHAPE}")
_TRAILING_TIME = re.compile(rf"{_TIME_SHAPE}$")

_DOT_CRON = r"\S+(?:\.\S+){4,5}"
_LEADING_CRON = re.compile(rf"^{_DOT_CRON}")
_TRAILING_CRON = re.compile(rf"{_DOT_CRON}$")

_MESSAGE_LEAD_TRIM = " \t，,：:；;、"

ChatProvider = Callable[[], tuple[str, str | None]]


def normalize_text(text: str) -> str:
    """全角转半角（＠ ： ＊ 全角数字等）；NFKC 不会转换中文句号。"""

    return unicodedata.normalize("NFKC", text)


def _char_spaced(text: str) -> str:
    """每个字符之间允许任意空白，兼容 OCR 在词内插空格。"""

    return r"\s*".join(re.escape(ch) for ch in text)


def normalize_cron(trigger: str) -> str:
    """把 '.'（含中文句号）视为 cron 字段分隔符，返回单空格分隔的表达式。"""

    return " ".join(trigger.replace("。", ".").replace(".", " ").split())


def parse_once_trigger(trigger: str) -> datetime | None:
    text = " ".join(trigger.replace("。", ".").split())
    clock = _DOTTED_CLOCK.match(text)
    if clock:
        # dateutil 会把 "18.00" 解析成午夜，这里先还原成 18:00
        text = f"{clock.group(1)}:{clock.group(2)}"
    parsed = parse_once(text)
    if parsed is None:
        compact = re.sub(r"\s+", "", text)
        if compact != text:
            parsed = parse_once(compact)
    return parsed


def cron_interval_error(expr: str, min_cron_interval_minutes: int) -> str | None:
    """返回拒绝文案；None 表示通过。表达式无法计算触发点时按格式错误处理。"""

    try:
        min_gap = cron_min_interval(expr)
    except Exception:
        return BAD_TIME_REPLY
    limit = timedelta(minutes=min_cron_interval_minutes)
    if min_cron_interval_minutes > 0 and min_gap < limit:
        return CRON_INTERVAL_REPLY.format(minutes=min_cron_interval_minutes)
    return None


def build_reminder(
    sender: str,
    trigger: str,
    message: str,
    dispatch_id: str,
    *,
    is_cron: bool,
    trigger_dt: datetime | None = None,
    chat_title: str = "",
    chat_type: str | None = None,
) -> Reminder:
    return Reminder(
        id=str(uuid.uuid4()),
        trigger_time=trigger,
        is_cron=is_cron,
        sender=sender,
        message=message,
        dispatch_id=dispatch_id,
        created_at=datetime.now().isoformat(timespec="seconds"),
        trigger_dt=trigger_dt.isoformat(timespec="seconds") if trigger_dt else None,
        last_fired=None,
        chat_title=chat_title,
        chat_type=chat_type,
    )


def register_reminder(
    store: ReminderStore,
    trigger: str,
    sender: str,
    message: str,
    dispatch_id: str,
    *,
    chat_title: str = "",
    chat_type: str | None = None,
    min_cron_interval_minutes: int = 15,
) -> tuple[Reminder | None, str]:
    """按触发条件登记提醒，返回 (提醒或 None, 回复文案)；落盘异常直接抛出。"""

    trigger = trigger.strip()
    if not trigger:
        return None, EMPTY_TIME_REPLY

    cron = normalize_cron(trigger)
    if is_cron(cron):
        error = cron_interval_error(cron, min_cron_interval_minutes)
        if error is not None:
            return None, error
        reminder = build_reminder(
            sender,
            cron,
            message,
            dispatch_id,
            is_cron=True,
            chat_title=chat_title,
            chat_type=chat_type,
        )
        store.add(reminder)
        return reminder, f"好的，我会按 cron 表达式 {cron} 提醒你。"

    trigger_dt = parse_once_trigger(trigger)
    if trigger_dt is None:
        return None, BAD_TIME_REPLY
    reminder = build_reminder(
        sender,
        trigger,
        message,
        dispatch_id,
        is_cron=False,
        trigger_dt=trigger_dt,
        chat_title=chat_title,
        chat_type=chat_type,
    )
    store.add(reminder)
    return reminder, f"好的，我会在 {trigger_dt:%Y-%m-%d %H:%M} 提醒你。"


def _is_trigger_text(text: str) -> bool:
    if not text:
        return False
    if is_cron(normalize_cron(text)):
        return True
    return parse_once_trigger(text) is not None


def _leading_trigger(text: str) -> str | None:
    cron_match = _LEADING_CRON.match(text)
    if cron_match is not None:
        candidate = cron_match.group(0)
        if is_cron(normalize_cron(candidate)):
            return candidate
        return None

    time_match = _LEADING_TIME.match(text)
    if time_match is not None:
        candidate = time_match.group(0)
        if _is_trigger_text(candidate):
            return candidate
    return None


def _trailing_trigger(text: str) -> str | None:
    cron_match = _TRAILING_CRON.search(text)
    if cron_match is not None:
        candidate = cron_match.group(0)
        if is_cron(normalize_cron(candidate)):
            return candidate
        return None

    time_match = _TRAILING_TIME.search(text)
    if time_match is not None:
        candidate = time_match.group(0)
        if _is_trigger_text(candidate):
            return candidate
    return None


def _clean_message(text: str) -> str:
    return text.lstrip(_MESSAGE_LEAD_TRIM).rstrip()


def _join_message(*parts: str) -> str:
    return " ".join(part for part in (_clean_message(p) for p in parts) if part)


def resolve_trigger(left: str, right: str) -> tuple[str, str] | None:
    """在「提醒我」左右两侧找出触发时间，返回 (时间, 信息)；找不到返回 None。"""

    if _is_trigger_text(left):
        return left, _clean_message(right)
    if _is_trigger_text(right):
        return right, _clean_message(left)

    prefix = _leading_trigger(right)
    if prefix is not None:
        remainder = _clean_message(right[len(prefix):])
        return prefix, _join_message(left, remainder)

    suffix = _trailing_trigger(left)
    if suffix is not None:
        remainder = _clean_message(left[: len(left) - len(suffix)])
        return suffix, _join_message(remainder, right)

    return None


def _clip_reply(text: str) -> str:
    if len(text) <= MAX_RESPONSE_TEXT:
        return text
    return text[: MAX_RESPONSE_TEXT - 1] + ELLIPSIS


def _consume(offer: Offer, text: str) -> Decision:
    """终止链路并回复。

    网关要求非 can_rewrite 应用原样带回已有 response 项，否则整次 response
    改动会被忽略，回复发不出去。
    """

    return Decision.consume(
        response=[
            *(ResponseItem.keep(item.id) for item in offer.response),
            ResponseItem.new(text=_clip_reply(text)),
        ]
    )


def _reminder_next_dt(reminder: Reminder) -> datetime:
    try:
        if reminder.is_cron:
            base = reminder.last_fired_dt() or reminder.created_dt()
            return make_cron(reminder.trigger_time, base).get_next(datetime)
        return reminder.trigger_datetime() or datetime.max
    except Exception:
        return datetime.max


def _reminder_item(reminder: Reminder) -> str:
    if reminder.is_cron:
        head = f"cron {reminder.trigger_time}"
    else:
        try:
            trigger_dt = reminder.trigger_datetime()
        except ValueError:
            trigger_dt = None
        head = f"{trigger_dt:%Y-%m-%d %H:%M}" if trigger_dt else reminder.trigger_time
    message = (
        reminder.message.replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
    )
    text = f"{head} {message}".strip()
    if reminder.chat_title:
        text = f"{text} · {reminder.chat_title}"
    return text


def build_list_reply(reminders: list[Reminder], sender: str) -> str:
    """生成「我的提醒」列表文案，按下次触发时间排序，最多列 LIST_MAX_ITEMS 条。"""

    if not reminders:
        return EMPTY_LIST_REPLY.format(sender=sender)
    ordered = sorted(reminders, key=lambda r: (_reminder_next_dt(r), r.created_at))
    lines = [
        f"{index}. {_reminder_item(reminder)}"
        for index, reminder in enumerate(ordered[:LIST_MAX_ITEMS], 1)
    ]
    if len(ordered) > LIST_MAX_ITEMS:
        lines.append(ELLIPSIS)
    return LIST_HEADER.format(sender=sender) + "\n" + "\n".join(lines)


class OfferHandler:
    def __init__(
        self,
        bot_name: str,
        store: ReminderStore,
        *,
        min_cron_interval_minutes: int = 15,
        chat_provider: ChatProvider | None = None,
    ) -> None:
        self.store = store
        self.min_cron_interval_minutes = max(0, int(min_cron_interval_minutes))
        self.chat_provider: ChatProvider = chat_provider or (lambda: ("", None))
        bot = _char_spaced(normalize_text(bot_name))
        self.mention_pattern = re.compile(rf"@\s*{bot}")
        self.keyword_pattern = re.compile(_char_spaced("提醒我"))
        self.list_command_pattern = re.compile(
            rf"{_char_spaced('我的提醒')}[。.!！？?]*"
        )

    def _handle_list(self, offer: Offer) -> Decision:
        reminders = [
            reminder for reminder in self.store.snapshot()
            if reminder.sender == offer.sender
        ]
        reply = build_list_reply(reminders, offer.sender)
        log.info(
            "查询提醒 sender=%s count=%s dispatch_id=%s offer_id=%s",
            offer.sender,
            len(reminders),
            offer.dispatch_id,
            offer.offer_id,
        )
        return _consume(offer, reply)

    def handle(self, offer: Offer) -> Decision:
        content = normalize_text(offer.content or "").strip()
        if self.mention_pattern.search(content) is None:
            log.info(
                "消息未提及机器人，跳过 offer_id=%s dispatch_id=%s content=%s",
                offer.offer_id,
                offer.dispatch_id,
                content,
            )
            return Decision.rewrite()

        body = self.mention_pattern.sub("", content, count=1)
        if self.list_command_pattern.fullmatch(body.strip()):
            return self._handle_list(offer)

        keyword = self.keyword_pattern.search(body)
        if keyword is None:
            log.info(
                "消息缺少「提醒我」，跳过 offer_id=%s dispatch_id=%s content=%s",
                offer.offer_id,
                offer.dispatch_id,
                content,
            )
            return Decision.rewrite()

        left = body[: keyword.start()].strip()
        right = body[keyword.end():].strip()

        resolved = resolve_trigger(left, right)
        if resolved is None:
            reply = EMPTY_TIME_REPLY if not left else BAD_TIME_REPLY
            log.info(
                "提醒时间无法解析 dispatch_id=%s offer_id=%s left=%s right=%s",
                offer.dispatch_id,
                offer.offer_id,
                left,
                right,
            )
            return _consume(offer, reply)
        trigger, message = resolved

        chat_title, chat_type = self.chat_provider()
        if not chat_title:
            log.info(
                "当前会话未知，拒绝登记 dispatch_id=%s offer_id=%s",
                offer.dispatch_id,
                offer.offer_id,
            )
            return _consume(offer, UNKNOWN_CHAT_REPLY)

        try:
            reminder, reply = register_reminder(
                self.store,
                trigger,
                offer.sender,
                message,
                offer.dispatch_id,
                chat_title=chat_title,
                chat_type=chat_type,
                min_cron_interval_minutes=self.min_cron_interval_minutes,
            )
        except Exception:
            log.exception("登记提醒失败 dispatch_id=%s", offer.dispatch_id)
            return _consume(offer, REGISTER_FAILED_REPLY)

        if reminder is not None:
            reply = with_mention(offer.sender, reply)

        if reminder is None:
            log.info(
                "提醒未登记 dispatch_id=%s offer_id=%s trigger=%s reply=%s",
                offer.dispatch_id,
                offer.offer_id,
                trigger,
                reply,
            )
        elif reminder.is_cron:
            log.info(
                "登记 cron 提醒 sender=%s chat=%s trigger_time=%s dispatch_id=%s "
                "offer_id=%s reminder_id=%s",
                offer.sender,
                chat_title,
                reminder.trigger_time,
                offer.dispatch_id,
                offer.offer_id,
                reminder.id,
            )
        else:
            log.info(
                "登记一次性提醒 sender=%s chat=%s trigger_time=%s trigger_dt=%s "
                "dispatch_id=%s offer_id=%s reminder_id=%s",
                offer.sender,
                chat_title,
                reminder.trigger_time,
                reminder.trigger_dt,
                offer.dispatch_id,
                offer.offer_id,
                reminder.id,
            )
        return _consume(offer, reply)
