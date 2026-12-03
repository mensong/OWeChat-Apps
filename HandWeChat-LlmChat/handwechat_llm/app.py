# -*- coding: utf-8 -*-
"""网关消费应用主循环：记录聊天上下文，只对 @ 消息回复。"""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from dataclasses import dataclass
import logging

from handwechat_gateway_sdk import Decision, GatewayClient

from .config import AppConfig
from .chat_title import normalize_chat_title
from .llm import LLMClient
from .memory import ChatMemory, MemoryStore
from .reply import split_reply
from .trigger import find_bot_mention

_JOB_RECORD = "record"
_JOB_REPLY = "reply"
_JOB_HINT = "hint"
_JOB_BOT_REPLY = "bot_reply"


@dataclass(frozen=True)
class _Job:
    kind: str
    chat: str
    sender: str
    content: str
    prompt: str
    dispatch_id: str
    offer_id: str
    received_at: str
    reply_id: str = ""
    app_id: str = ""


class LLMApp:
    def __init__(
        self,
        config: AppConfig,
        *,
        llm: LLMClient | None = None,
        client: GatewayClient | None = None,
    ):
        self.config = config
        self.logger = logging.getLogger(__name__)
        self.llm = llm or LLMClient(config.llm, self.logger)
        self.memory = MemoryStore(config.memory, self.logger)
        self.memory.migrate_titles()

        rules = (
            list(config.gateway.rules)
            if config.gateway.rules is not None
            else None
        )
        self.client = client or GatewayClient(
            app_id=config.gateway.app_id,
            token=config.gateway.token,
            url=config.gateway.url,
            rules=rules,
            on_offer=self._on_offer,
            on_connected=self._on_connected,
            on_chat_changed=self._on_chat_changed,
            on_send_result=self._on_send_result,
            on_bot_reply=self._on_bot_reply,
            reconnect_seconds=config.gateway.reconnect_seconds,
            handshake_timeout=config.gateway.handshake_timeout,
            logger=self.logger,
        )

        self._queues: dict[str, asyncio.Queue[_Job]] = {}
        self._workers: set[asyncio.Task] = set()
        self._dedupe: OrderedDict[str, None] = OrderedDict()
        self._semaphore = asyncio.Semaphore(config.runtime.max_concurrency)
        self._closed = False

    async def run(self) -> None:
        self._log_startup()
        try:
            await self.client.run()
        finally:
            await self.stop()

    async def stop(self) -> None:
        if self._closed:
            return
        self._closed = True
        await self.client.stop()
        tasks = list(self._workers)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        await self.llm.close()

    # ---- 网关回调 ----

    def _on_offer(self, offer) -> Decision:
        context = self.client.context
        raw_chat = (context.chat_title if context is not None else "") or "default"
        chat = normalize_chat_title(raw_chat) or "default"
        chat_type = context.chat_type if context is not None else None
        if chat != raw_chat:
            self.logger.debug("会话名归一化 %r -> %r", raw_chat, chat)

        if offer.confidence + 1e-9 < self.config.runtime.min_confidence:
            self.logger.debug(
                "忽略低可信度消息 id=%s confidence=%.2f",
                offer.message_id,
                offer.confidence,
            )
            return Decision.rewrite()

        if str(offer.message.get("type") or "text") == "time":
            self.logger.debug(
                "忽略时间分隔符 id=%s content=%r",
                offer.message_id,
                offer.content,
            )
            return Decision.rewrite()

        content = (offer.content or "").strip()
        if not content:
            return Decision.rewrite()

        matched, prompt = find_bot_mention(offer.content, self.config.bot.names)
        if offer.dispatch_id and not self._remember_dispatch(offer.dispatch_id):
            return Decision.consume() if matched else Decision.rewrite()

        received_at = str(offer.message.get("received_at") or "")
        if not matched:
            self.logger.debug(
                "记录消息 chat=%s type=%s sender=%s 长度=%d",
                chat,
                chat_type,
                offer.sender,
                len(content),
            )
            self._enqueue(
                _Job(
                    kind=_JOB_RECORD,
                    chat=chat,
                    sender=offer.sender,
                    content=offer.content,
                    prompt="",
                    dispatch_id=offer.dispatch_id,
                    offer_id=offer.offer_id,
                    received_at=received_at,
                )
            )
            return Decision.rewrite()

        self.logger.info(
            "收到 @ 消息 dispatch=%s chat=%s type=%s sender=%s 正文长度=%d",
            offer.dispatch_id,
            chat,
            chat_type,
            offer.sender,
            len(prompt),
        )
        kind = _JOB_REPLY if prompt else _JOB_HINT
        self._enqueue(
            _Job(
                kind=kind,
                chat=chat,
                sender=offer.sender,
                content=offer.content,
                prompt=prompt,
                dispatch_id=offer.dispatch_id,
                offer_id=offer.offer_id,
                received_at=received_at,
            )
        )
        return Decision.consume()

    def _on_connected(self, pin) -> None:
        context = self.client.context
        self.logger.info(
            "已连接网关 app_id=%s chat=%s chat_type=%s",
            self.config.gateway.app_id,
            getattr(context, "chat_title", ""),
            getattr(context, "chat_type", None),
        )
        if pin is not None:
            self.logger.warning(
                "网关报告了置顶状态（app=%s state=%s），本应用不使用置顶",
                pin.app_id,
                pin.state,
            )

    def _on_chat_changed(self, info) -> None:
        self.logger.info(
            "聊天切换 chat=%s type=%s", info.chat_title, info.chat_type
        )

    def _on_bot_reply(self, reply) -> None:
        if not self.config.memory.record_bot_replies:
            return

        item_app = str(getattr(reply, "item_app", "") or "").strip()
        source_app = str(getattr(reply, "app_id", "") or "").strip()
        app_id = item_app or source_app or "unknown"
        if app_id == self.config.gateway.app_id:
            return

        chat = normalize_chat_title(
            str(getattr(reply, "chat_title", "") or "")
        )
        if not chat:
            context = self.client.context
            chat = (
                normalize_chat_title(
                    str(getattr(context, "chat_title", "") or "")
                )
                or "default"
            )

        text = str(getattr(reply, "text", "") or "").strip()
        images = getattr(reply, "images", ()) or ()
        if not text and not images:
            return
        if text and images:
            content = f"{text} [图片]"
        elif images:
            content = "[图片]"
        else:
            content = text

        reply_id = str(getattr(reply, "reply_id", "") or "")
        self.logger.debug(
            "记录机器人回复 chat=%s app=%s reply_id=%s 长度=%d 图片=%d",
            chat,
            app_id,
            reply_id,
            len(text),
            len(images),
        )
        self._enqueue(
            _Job(
                kind=_JOB_BOT_REPLY,
                chat=chat,
                sender=app_id,
                content=content,
                prompt="",
                dispatch_id="",
                offer_id="",
                received_at=str(
                    getattr(reply, "completed_at", "")
                    or getattr(reply, "sent_at", "")
                    or ""
                ),
                reply_id=reply_id,
                app_id=app_id,
            )
        )

    def _on_send_result(self, result) -> None:
        if not result.final:
            return
        if result.ok:
            self.logger.info(
                "发送完成 request=%s part=%d/%d status=%s",
                result.request_id,
                result.part_index + 1,
                result.part_count,
                result.status,
            )
        else:
            self.logger.warning(
                "发送失败 request=%s status=%s error=%s code=%s",
                result.request_id,
                result.status,
                result.error,
                result.error_code,
            )

    # ---- 任务调度 ----

    def _enqueue(self, job: _Job) -> None:
        queue = self._queues.get(job.chat)
        if queue is None:
            queue = asyncio.Queue()
            self._queues[job.chat] = queue
            worker = asyncio.get_running_loop().create_task(
                self._worker(job.chat, queue)
            )
            self._workers.add(worker)
            worker.add_done_callback(self._workers.discard)
        queue.put_nowait(job)

    async def _worker(self, chat: str, queue: asyncio.Queue) -> None:
        while True:
            job = await queue.get()
            try:
                if job.kind == _JOB_RECORD:
                    memory = self._record(job)
                    await self._compress_if_needed(memory)
                elif job.kind == _JOB_HINT:
                    memory = self._record(job)
                    hint = self.config.reply.empty_mention_reply
                    if hint:
                        await self._send_chunk(
                            chat, job.dispatch_id, job.sender, hint, 0
                        )
                    await self._compress_if_needed(memory)
                elif job.kind == _JOB_BOT_REPLY:
                    memory = self._record_bot_reply(job)
                    await self._compress_if_needed(memory)
                else:
                    await self._process_reply(job)
            except asyncio.CancelledError:
                raise
            except Exception:
                self.logger.exception(
                    "处理消息失败 dispatch=%s chat=%s", job.dispatch_id, chat
                )
            finally:
                queue.task_done()

    def _record(self, job: _Job) -> ChatMemory:
        memory = self.memory.get(job.chat)
        if memory.find_dispatch(job.dispatch_id) is not None:
            return memory
        memory.add_user(
            job.content,
            job.sender,
            ts=job.received_at or None,
            dispatch_id=job.dispatch_id,
        )
        self.memory.save(memory)
        return memory

    def _record_bot_reply(self, job: _Job) -> ChatMemory:
        memory = self.memory.get(job.chat)
        if job.reply_id and memory.find_reply(job.reply_id) is not None:
            return memory
        memory.add_bot_reply(
            job.content,
            job.app_id,
            ts=job.received_at or None,
            reply_id=job.reply_id,
        )
        self.memory.save(memory)
        return memory

    async def _process_reply(self, job: _Job) -> None:
        memory = self._record(job)
        await self._compress_if_needed(memory)

        messages = self._build_messages(memory, job)
        try:
            async with self._semaphore:
                reply = await self.llm.complete(messages)
        except Exception as exc:
            self.logger.warning(
                "模型调用失败 dispatch=%s：%s", job.dispatch_id, exc
            )
            await self._send_fallback(job, self.config.reply.error_reply)
            return

        reply = (reply or "").strip()
        if not reply:
            self.logger.warning("模型返回空内容 dispatch=%s", job.dispatch_id)
            await self._send_fallback(job, self.config.reply.error_reply)
            return

        memory.add_assistant(reply)
        self.memory.save(memory)

        prefix = self.config.reply.prefix.strip()
        budget = self.config.reply.max_chars
        if prefix:
            budget = max(budget - len(prefix) - 1, 1)

        for index, chunk in enumerate(split_reply(reply, budget)):
            if prefix:
                chunk = f"{prefix} {chunk}"
            if (
                index == 0
                and self.config.reply.mention_sender
                and _can_mention(job.sender)
            ):
                chunk = f"[@{job.sender}] {chunk}"
            await self._send_chunk(
                job.chat, job.dispatch_id, job.sender, chunk, index
            )

        await self._compress_if_needed(memory)

    def _build_messages(self, memory: ChatMemory, job: _Job) -> list[dict]:
        system = self.config.bot.system_prompt
        system += f"\n\n当前聊天：{job.chat}"
        if memory.summary:
            system += f"\n\n【此前对话摘要】\n{memory.summary}"
        if self.config.memory.record_bot_replies:
            system += (
                "\n\n【注意】聊天记录中以「[机器人:应用ID]」开头的是"
                "其他机器人的回复，不是你自己的发言。"
            )
        return [{"role": "system", "content": system}, *memory.render()]

    async def _compress_if_needed(self, memory: ChatMemory) -> None:
        config = self.config.memory
        for _ in range(3):
            if not memory.needs_compression(config.max_messages):
                return
            segment = memory.compression_segment(
                config.keep_recent, config.compress_batch
            )
            if not segment:
                return

            transcript = "\n".join(message.render() for message in segment)
            prompt = (
                f"已有摘要：\n{memory.summary or '（无）'}\n\n"
                f"需要并入摘要的新对话：\n{transcript}"
            )
            messages = [
                {
                    "role": "system",
                    "content": (
                        "你是对话记忆压缩器。把给出的聊天记录和已有摘要合并成一份"
                        "简洁摘要，保留群聊背景、人物、事实、偏好、约定和未完成的"
                        "话题，去掉寒暄、重复内容和无关的刷屏。直接输出摘要正文，"
                        f"不超过 {config.summary_max_chars} 字。"
                    ),
                },
                {"role": "user", "content": prompt},
            ]

            try:
                async with self._semaphore:
                    summary = await self.llm.complete(
                        messages,
                        temperature=0.2,
                        max_tokens=min(
                            2000, max(600, config.summary_max_chars * 2)
                        ),
                    )
            except Exception as exc:
                self.logger.warning(
                    "记忆压缩失败，丢弃最旧 %d 条：%s", len(segment), exc
                )
                memory.drop_oldest(len(segment))
                self.memory.save(memory)
                continue

            summary = (summary or "").strip()
            if not summary:
                self.logger.warning(
                    "记忆压缩返回空内容，丢弃最旧 %d 条", len(segment)
                )
                memory.drop_oldest(len(segment))
                self.memory.save(memory)
                continue

            memory.apply_summary(
                len(segment), summary[: config.summary_max_chars]
            )
            self.memory.save(memory)
            self.logger.info(
                "记忆压缩完成 chat=%s 压缩=%d 剩余=%d 摘要长度=%d",
                memory.chat,
                len(segment),
                len(memory.messages),
                len(memory.summary),
            )

    # ---- 发送 ----

    async def _send_fallback(self, job: _Job, text: str) -> None:
        if not text:
            return
        await self._send_chunk(job.chat, job.dispatch_id, job.sender, text, 0)

    async def _send_chunk(
        self,
        chat: str,
        dispatch_id: str,
        sender: str,
        text: str,
        index: int,
    ) -> None:
        text = (text or "").strip()
        if not text:
            return
        request_id = f"llm:{dispatch_id}:{index}"
        try:
            await self.client.send(
                text, request_id=request_id, dispatch_id=dispatch_id
            )
            self.logger.info(
                "已提交回复 chat=%s dispatch=%s part=%d 长度=%d",
                chat,
                dispatch_id,
                index,
                len(text),
            )
        except Exception:
            self.logger.exception(
                "回复发送失败 dispatch=%s part=%d", dispatch_id, index
            )

    # ---- 辅助 ----

    def _remember_dispatch(self, dispatch_id: str) -> bool:
        if dispatch_id in self._dedupe:
            return False
        self._dedupe[dispatch_id] = None
        while len(self._dedupe) > self.config.runtime.dedupe_size:
            self._dedupe.popitem(last=False)
        return True

    def _log_startup(self) -> None:
        config = self.config
        self.logger.info(
            "启动 app_id=%s url=%s",
            config.gateway.app_id,
            config.gateway.url,
        )
        self.logger.info(
            "机器人别名=%s 规则=%s",
            list(config.bot.names),
            list(config.gateway.rules or ()),
        )
        self.logger.info(
            "模型 endpoint=%s model=%s key=%s",
            config.llm.endpoint,
            config.llm.model,
            "已配置" if config.llm.api_key else "未配置",
        )
        self.logger.info(
            "记忆 max=%d keep=%d batch=%d persist=%s dir=%s",
            config.memory.max_messages,
            config.memory.keep_recent,
            config.memory.compress_batch,
            config.memory.persist,
            config.memory.dir,
        )
        if not config.llm.api_key:
            self.logger.warning(
                "llm.api_key 为空；如果接口需要鉴权，请求会返回 401"
            )


def _can_mention(sender: str) -> bool:
    return bool(sender) and sender != "对方" and not any(
        char in sender for char in "[]\r\n"
    )
