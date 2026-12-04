# -*- coding: utf-8 -*-
"""网关消费应用：收到 offer 后归一内容并 rewrite 放行。"""

from __future__ import annotations

import asyncio
import logging
from typing import Optional

from handwechat_gateway_sdk import Decision, Offer, ResponseItem

from .config import ConfigStore, DispatchConfig
from .llm import LLMError, LLMNormalizer, LLMRewrite, LLMSettings
from .memory import MemoryLink
from .normalize import NormalizeResult


class DispatchApp:
    """把 :class:`~handwechat_dispatch.config.ConfigStore` 接到网关回调。"""

    def __init__(
        self,
        store: ConfigStore,
        logger: Optional[logging.Logger] = None,
        memory: Optional[MemoryLink] = None,
        context_getter=None,
    ) -> None:
        self.store = store
        self.logger = logger or logging.getLogger("handwechat_dispatch")
        self.memory = memory or MemoryLink(self.logger)
        self._context_getter = context_getter
        self._llm_lock = asyncio.Lock()
        self._llm_settings: Optional[LLMSettings] = None
        self._llm: Optional[LLMNormalizer] = None

    async def close(self) -> None:
        async with self._llm_lock:
            if self._llm is not None:
                await self._llm.close()
                self._llm = None
                self._llm_settings = None
        await self.memory.close()

    async def on_offer(self, offer: Offer) -> Decision:
        config = self.store.current()
        sender = config.normalizer.replace_keywords(offer.sender)
        if sender != offer.sender:
            sender = sender.strip()
        message_type = offer.message.get("type")
        if (
            config.skip_non_text
            and isinstance(message_type, str)
            and message_type
            and message_type != "text"
        ):
            if sender != offer.sender:
                return self._rewrite(config, offer, None, {}, sender=sender)
            return Decision.rewrite()

        chat, chat_type = self._chat_context()
        result = config.normalizer.normalize(offer.content)
        context = ""
        if self._needs_llm(config, result) and chat and config.memory.enabled:
            # 先取上下文再写当前消息，避免把当前消息重复喂给模型；
            # 写入放在 LLM 调用之前，保证记忆顺序与消息到达顺序一致。
            context = await self.memory.context_text(
                config.memory, chat, config.gateway.app_id
            )
        await self._record_message(
            config,
            offer,
            sender,
            result.content if result.changed else None,
            message_type,
            chat,
            chat_type,
        )
        llm_result = await self._try_llm(config, result, context)
        if llm_result is not None:
            extra = result.to_extra()
            extra["reason"] = "llm"
            extra["command"] = llm_result.command
            extra["llm"] = llm_result.to_extra()
            content = "{} {}".format(
                config.normalizer.mention.canonical_text,
                llm_result.content,
            )
            return self._rewrite(config, offer, content, extra, sender=sender)
        if not result.changed and sender == offer.sender:
            return Decision.rewrite()
        content = result.content if result.changed else None
        extra = result.to_extra() if result.changed else {}
        return self._rewrite(config, offer, content, extra, sender=sender)

    @staticmethod
    def _needs_llm(config: DispatchConfig, result: NormalizeResult) -> bool:
        settings = config.llm
        if not settings.enabled:
            return False
        if not result.addressed_to_bot or result.command is not None:
            return False
        body = result.body.strip()
        return bool(body) and len(body) <= settings.max_input_chars

    async def _try_llm(
        self, config: DispatchConfig, result: NormalizeResult, context: str
    ) -> Optional[LLMRewrite]:
        if not self._needs_llm(config, result):
            return None
        body = result.body.strip()
        try:
            normalizer = await self._llm_for(config.llm)
            return await normalizer.rewrite(body, context=context)
        except LLMError as exc:
            self.logger.warning("LLM 归一失败，原样放行：%s", exc)
        except Exception:
            self.logger.exception("LLM 归一异常，原样放行")
        return None

    async def _record_message(
        self,
        config: DispatchConfig,
        offer: Offer,
        sender: str,
        content: Optional[str],
        message_type,
        chat: str,
        chat_type: Optional[str],
    ) -> None:
        if not chat or not config.memory.enabled:
            return
        if isinstance(message_type, str) and message_type and message_type != "text":
            return
        text = content if content is not None else offer.content
        await self.memory.record_user(
            config.memory,
            chat=chat,
            chat_type=chat_type,
            sender=sender,
            content=text,
            message_id=offer.message_id,
            ts=str(offer.message.get("received_at") or ""),
        )

    async def on_bot_reply(self, reply) -> None:
        config = self.store.current()
        if not config.memory.enabled or not config.memory.record:
            return
        if str(getattr(reply, "status", "") or "") not in ("", "success"):
            return
        chat = str(getattr(reply, "chat_title", "") or "").strip()
        if not chat:
            chat, _ = self._chat_context()
        if not chat:
            return
        await self.memory.record_bot_reply(config.memory, reply, chat)

    def _chat_context(self) -> tuple[str, Optional[str]]:
        context = (
            self._context_getter() if self._context_getter is not None else None
        )
        title = str(getattr(context, "chat_title", "") or "").strip()
        chat_type = getattr(context, "chat_type", None)
        return title, chat_type

    async def _llm_for(self, settings: LLMSettings) -> LLMNormalizer:
        async with self._llm_lock:
            if self._llm is None or self._llm_settings != settings:
                if self._llm is not None:
                    await self._llm.close()
                self._llm = LLMNormalizer(settings, logger=self.logger)
                self._llm_settings = settings
            return self._llm

    def _rewrite(
        self,
        config: DispatchConfig,
        offer: Offer,
        content: Optional[str],
        extra: dict,
        sender: Optional[str] = None,
    ) -> Decision:
        payload = {"dispatch": extra} if config.emit_extra and extra else None
        response = None
        if (
            config.append_notice
            and content is not None
            and content != offer.content
        ):
            response = [ResponseItem.keep(item.id) for item in offer.response]
            response.append(ResponseItem.new(text=f"已归一：{content}"))

        new_sender = (
            sender if sender is not None and sender != offer.sender else None
        )
        if new_sender is not None:
            self.logger.info("发送者纠正 %r -> %r", offer.sender, new_sender)
        self.logger.info(
            "归一 %r -> %r（reason=%s command=%s mention=%s bot=%s llm=%s）",
            offer.content,
            content if content is not None else offer.content,
            extra.get("reason"),
            extra.get("command"),
            extra.get("mention"),
            extra.get("addressed_to_bot"),
            extra.get("llm"),
        )
        return Decision.rewrite(
            content=content,
            sender=new_sender,
            extra=payload,
            response=response,
        )
