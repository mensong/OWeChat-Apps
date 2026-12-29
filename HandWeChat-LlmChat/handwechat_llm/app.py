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
from .memory import MemoryContext, MemoryContextClient
from .persona import PersonaManager, parse_command
from .reply import split_reply, strip_decorations, strip_prefix
from .trigger import find_bot_mention

_JOB_REPLY = "reply"
_JOB_HINT = "hint"
_JOB_COMMAND = "command"


@dataclass(frozen=True)
class _Job:
    kind: str
    chat: str
    sender: str
    content: str
    prompt: str
    dispatch_id: str
    offer_id: str
    message_id: str = ""


class LLMApp:
    def __init__(
        self,
        config: AppConfig,
        *,
        llm: LLMClient | None = None,
        client: GatewayClient | None = None,
        memory: MemoryContextClient | None = None,
    ):
        self.config = config
        self.logger = logging.getLogger(__name__)
        self.llm = llm or LLMClient(config.llm, self.logger)
        self.memory = memory or MemoryContextClient(
            config.memory, config.gateway.app_id, self.logger
        )
        self.personas = PersonaManager(
            config.bot.personas,
            config.bot.default_persona,
            config.bot.persona_state_path,
            self.logger,
        )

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
        await self.memory.close()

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
        command = parse_command(prompt)
        if offer.dispatch_id and not self._remember_dispatch(offer.dispatch_id):
            return (
                Decision.consume()
                if matched or command is not None
                else Decision.rewrite()
            )

        if not matched and command is None:
            self.logger.debug(
                "跳过未 @ 消息 chat=%s type=%s sender=%s 长度=%d",
                chat,
                chat_type,
                offer.sender,
                len(content),
            )
            return Decision.rewrite()

        if command is not None:
            self.logger.info(
                "收到人格指令 dispatch=%s chat=%s type=%s sender=%s 指令=%s",
                offer.dispatch_id,
                chat,
                chat_type,
                offer.sender,
                command.kind,
            )
        else:
            self.logger.info(
                "收到 @ 消息 dispatch=%s chat=%s type=%s sender=%s 正文长度=%d",
                offer.dispatch_id,
                chat,
                chat_type,
                offer.sender,
                len(prompt),
            )
        if command is not None:
            kind = _JOB_COMMAND
        elif prompt:
            kind = _JOB_REPLY
        else:
            kind = _JOB_HINT
        self._enqueue(
            _Job(
                kind=kind,
                chat=chat,
                sender=offer.sender,
                content=offer.content,
                prompt=prompt,
                dispatch_id=offer.dispatch_id,
                offer_id=offer.offer_id,
                message_id=offer.message_id,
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
                if job.kind == _JOB_HINT:
                    hint = self.config.reply.empty_mention_reply
                    if hint:
                        await self._send_chunk(
                            chat, job.dispatch_id, job.sender, hint, 0
                        )
                elif job.kind == _JOB_COMMAND:
                    await self._process_command(job)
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

    async def _process_reply(self, job: _Job) -> None:
        context = await self.memory.fetch(job.chat, job.message_id)
        messages = self._build_messages(job, context)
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

        await self._send_reply_text(
            job, reply, mention_sender=self.config.reply.mention_sender
        )

    async def _process_command(self, job: _Job) -> None:
        command = parse_command(job.prompt)
        if command is None:
            return
        if command.kind == "list":
            text = self.personas.render_list()
        elif not command.name:
            text = "用法：切换机器人-人格名。\n\n" + self.personas.render_list()
        else:
            persona = self.personas.switch(command.name)
            if persona is None:
                self.logger.info(
                    "人格不存在 dispatch=%s name=%r",
                    job.dispatch_id,
                    command.name,
                )
                text = (
                    f"没有找到人格「{command.name}」。\n\n"
                    + self.personas.render_list()
                )
            else:
                self.logger.info(
                    "切换人格 dispatch=%s 当前=%s",
                    job.dispatch_id,
                    persona.name,
                )
                text = f"已切换人格为「{persona.name}」：{persona.description}"
        await self._send_reply_text(job, text, mention_sender=False)

    async def _send_reply_text(
        self, job: _Job, reply: str, *, mention_sender: bool
    ) -> None:
        prefix = self.config.reply.prefix.strip()
        decorated = reply
        reply = strip_decorations(reply, prefix)
        if decorated != reply:
            self.logger.info(
                "清理模型自带装饰 dispatch=%s 原开头=%r",
                job.dispatch_id,
                decorated[:20],
            )
        if not reply:
            self.logger.warning("回复内容为空 dispatch=%s", job.dispatch_id)
            await self._send_fallback(job, self.config.reply.error_reply)
            return

        budget = self.config.reply.max_chars
        if prefix:
            budget = max(budget - len(prefix) - 1, 1)

        for index, chunk in enumerate(split_reply(reply, budget)):
            if prefix:
                chunk = f"{prefix} {chunk}"
            if (
                index == 0
                and mention_sender
                and _can_mention(job.sender)
            ):
                chunk = f"[@{job.sender}] {chunk}"
            await self._send_chunk(
                job.chat, job.dispatch_id, job.sender, chunk, index
            )

    def _build_messages(
        self, job: _Job, context: MemoryContext | None
    ) -> list[dict]:
        persona = self.personas.current
        system = persona.prompt
        system += f"\n\n当前聊天：{job.chat}\n当前人格：{persona.name}"
        if (
            context is not None
            and context.summary
            and self.config.memory.include_summary
        ):
            system += f"\n\n【此前对话摘要】\n{context.summary}"
        system += (
            "\n\n【格式要求】回复正文直接说话，不要以「AI:」等前缀开头，"
            "也不要输出「[机器人:…]」「[@…]」这类标签。"
        )
        if self.config.memory.enabled:
            system += (
                "\n\n【注意】聊天记录中以「[机器人:应用ID]」开头的是"
                "其他机器人的回复，不是你自己的发言；不要模仿它们的格式，"
                "也不要复述它们的内容。"
            )
        rendered: list[dict] = (
            list(context.messages) if context is not None else []
        )
        rendered = self._strip_history_prefix(rendered)
        if (
            context is None
            or not job.message_id
            or job.message_id not in context.ids
        ):
            line = (
                f"{job.sender}：{job.content}"
                if job.sender
                else job.content
            )
            rendered.append({"role": "user", "content": line})
        return [{"role": "system", "content": system}, *rendered]

    def _strip_history_prefix(self, messages: list[dict]) -> list[dict]:
        """去掉历史里本应用回复的发送前缀，避免模型模仿该格式。"""

        prefix = self.config.reply.prefix.strip()
        if not prefix:
            return messages
        cleaned: list[dict] = []
        for message in messages:
            if message.get("role") == "assistant":
                content = strip_prefix(
                    str(message.get("content") or ""), prefix
                ).strip()
                if not content:
                    continue
                if content != message.get("content"):
                    message = {**message, "content": content}
            cleaned.append(message)
        return cleaned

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
            "人格 当前=%s 默认=%s 可选=%s",
            self.personas.current.name,
            self.personas.default.name,
            [persona.name for persona in self.personas.personas],
        )
        self.logger.info(
            "模型 endpoint=%s model=%s key=%s",
            config.llm.endpoint,
            config.llm.model,
            "已配置" if config.llm.api_key else "未配置",
        )
        self.logger.info(
            "记忆 enabled=%s url=%s 上下文=%d条/%d字",
            config.memory.enabled,
            config.memory.base_url,
            config.memory.max_messages,
            config.memory.max_chars,
        )
        if not config.llm.api_key:
            self.logger.warning(
                "llm.api_key 为空；如果接口需要鉴权，请求会返回 401"
            )


def _can_mention(sender: str) -> bool:
    return bool(sender) and sender != "对方" and not any(
        char in sender for char in "[]\r\n"
    )
