# -*- coding: utf-8 -*-
"""网关接入应用：组合 SDK 客户端、去重路由与骰子引擎。

对接说明（对应《网关应用接入指南.md》）：
- 连接与握手、心跳、断线重连由 SDK GatewayClient 处理。
- hello 帧携带 rules 上报网关匹配规则（默认由指令常量推导），网关只把
  命中的消息询问到本应用；置顶期间网关绕过规则，全部消息仍会送达。
- pin / unpin 只能通过 decision 帧的 pin 字段表达：开局与游戏进行中的
  每次 consume 显式 pin=true 续期；offer 驱动的结束 consume + pin=false；
  定时器驱动的结束（无人下注）没有 offer 可回，依赖置顶 TTL 自动到期。
- 回复走慢路径：先回 consume，再发 send 帧，按 request_id 对应回执，
  final failed 时重试。
- 一次监听只绑定一个会话，群隔离键使用网关上下文的 chat_title。
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from collections import deque
from dataclasses import dataclass
from typing import Optional

from handwechat_gateway_sdk import GatewayClient, PinInfo, SendResult

from .config import GameConfig
from .database import DatabaseClient, SharedWallet
from .engine import CMD_END, CMD_HELP, CMD_START, DiceEngine, EngineHooks
from .router import OfferRouter

OUTBOX_LIMIT = 100


@dataclass
class _PendingSend:
    group: str
    text: str
    dispatch_id: str
    attempts_left: int


class DiceGatewayClient(GatewayClient):
    """补充协议 2 的可选 unpin 帧：没有 offer 时主动撤销置顶。"""

    async def unpin(self) -> None:
        await self._send({"type": "unpin"})


class DiceApp:
    def __init__(self, config: GameConfig, client: Optional[GatewayClient] = None,
                 wallet=None):
        self.config = config
        self.client = client
        self.logger = logging.getLogger("disbo.app")
        self.wallet = wallet or SharedWallet(
            DatabaseClient(
                config.database_url,
                config.database_token,
                config.database_timeout_seconds,
            )
        )
        hooks = EngineHooks(
            send_text=self._send_text,
            wallet=self.wallet,
            unpin_app=self._request_unpin,
            logger=logging.getLogger("disbo.engine"),
        )
        self.engine = DiceEngine(config, hooks)
        self.router = OfferRouter(
            self.engine, config, logging.getLogger("disbo.router")
        )
        self._pending: dict = {}
        self._outbox: deque = deque()
        self._background: set = set()
        self._recovery_pending = False

    # ---------- SDK 回调 ----------

    async def on_offer(self, offer) -> object:
        group = self.current_group()
        recover = self._recovery_pending and offer.pinned
        try:
            return await self.router.handle_offer(
                offer, group, recover=recover
            )
        finally:
            if recover:
                self._recovery_pending = False

    def on_send_result(self, result: SendResult) -> None:
        if result.request_id and result.request_id in self._pending:
            if not result.final:
                return
            pending = self._pending.pop(result.request_id)
            if result.ok:
                self.logger.info(
                    "发送成功 group=%s request_id=%s text=%r",
                    pending.group,
                    result.request_id,
                    pending.text,
                )
                return
            self.logger.error(
                "发送失败 group=%s request_id=%s error=%s text=%r",
                pending.group,
                result.request_id,
                result.error,
                pending.text,
            )
            self._retry_send(pending)
            return
        if result.final and not result.ok:
            self.logger.error(
                "发送失败 request_id=%s offer_id=%s error=%s",
                result.request_id,
                result.offer_id,
                result.error,
            )

    async def on_pin_expired(self, pin: PinInfo) -> None:
        self.logger.info("置顶已到期 pin_state=%s", pin.state)
        # 退款要走钱包接口，不能阻塞 SDK 的接收循环（心跳/消息都在里面）。
        self._spawn(self.engine.handle_pin_expired())

    def on_connected(self, pin: Optional[PinInfo]) -> None:
        if pin is None and self.engine.has_game:
            self.logger.warning(
                "重连后网关无置顶状态，进行中的对局可能失去优先询问权"
            )
        recovering = bool(
            pin is not None
            and pin.app_id == self.config.app_id
            and not self.engine.has_game
        )
        self._recovery_pending = recovering
        if recovering:
            self.logger.warning(
                "重连时网关仍有本应用置顶，等待首条消息后重建对局"
            )
        else:
            self.logger.info("已连接网关 pin=%s", pin)
        if self._outbox:
            self._spawn(self._flush_outbox())

    async def on_chat_changed(self, info) -> None:
        self.logger.info(
            "上游会话变化 chat_title=%r chat_type=%s",
            info.chat_title,
            info.chat_type,
        )
        self._spawn(self.engine.handle_chat_change(info.chat_title))

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._background.add(task)
        task.add_done_callback(self._background.discard)
        task.add_done_callback(self._log_task_error)

    def _log_task_error(self, task: asyncio.Task) -> None:
        if task.cancelled():
            return
        error = task.exception()
        if error is not None:
            self.logger.error("后台任务异常：%s", error, exc_info=error)

    def current_group(self) -> str:
        context = self.client.context if self.client is not None else None
        title = getattr(context, "chat_title", "") or ""
        return title or "default"

    # ---------- 发送 ----------

    async def _request_unpin(self) -> None:
        client = self.client
        unpin = getattr(client, "unpin", None)
        if client is None or not client.connected or unpin is None:
            return
        try:
            await unpin()
            self.logger.info("已请求网关撤销置顶")
        except Exception as exc:
            self.logger.warning("取消置顶请求失败：%s", exc)

    async def _send_text(self, group: str, text: str, dispatch_id: str = "") -> None:
        if self.client is None:
            self.logger.warning(
                "未配置网关客户端，消息未发送 group=%s text=%r", group, text
            )
            return
        pending = _PendingSend(
            group=group,
            text=text,
            dispatch_id=dispatch_id,
            attempts_left=max(1, self.config.send_retry_attempts),
        )
        await self._try_send(pending)

    async def _try_send(self, pending: _PendingSend) -> None:
        client = self.client
        if client is None or not client.connected:
            self._enqueue(pending)
            return
        request_id = self._new_request_id()
        try:
            await client.send(
                pending.text,
                request_id=request_id,
                dispatch_id=pending.dispatch_id,
            )
        except Exception as exc:  # noqa: BLE001 - 连接关闭等异常都要转入重试
            self.logger.warning(
                "发送入队失败 group=%s error=%s，转入后台重试 text=%r",
                pending.group,
                exc,
                pending.text,
            )
            self._retry_send(pending)
            return
        self._pending[request_id] = pending

    def _enqueue(self, pending: _PendingSend) -> None:
        if len(self._outbox) >= OUTBOX_LIMIT:
            dropped = self._outbox.popleft()
            self.logger.error(
                "待发队列已满，丢弃最早消息 group=%s text=%r",
                dropped.group,
                dropped.text,
            )
        self._outbox.append(pending)
        self.logger.warning(
            "网关未连接，消息转入待发队列 group=%s text=%r",
            pending.group,
            pending.text,
        )

    async def _flush_outbox(self) -> None:
        while self._outbox:
            client = self.client
            if client is None or not client.connected:
                return
            await self._try_send(self._outbox.popleft())

    def _retry_send(self, pending: _PendingSend) -> None:
        if pending.attempts_left <= 1:
            self.logger.error(
                "发送重试耗尽 group=%s text=%r", pending.group, pending.text
            )
            return
        pending.attempts_left -= 1
        asyncio.get_running_loop().create_task(self._delayed_retry(pending))

    async def _delayed_retry(self, pending: _PendingSend) -> None:
        await asyncio.sleep(self.config.send_retry_backoff_seconds)
        await self._try_send(pending)

    @staticmethod
    def _new_request_id() -> str:
        return f"disbo-{uuid.uuid4().hex[:12]}"


def default_rules() -> list:
    """由指令常量推导内置 hello.rules，避免规则与指令两处漂移。"""
    rules = [
        {"regex": rf"^\s*{re.escape(cmd)}\s*$"}
        for cmd in (CMD_START, CMD_END, CMD_HELP)
    ]
    rules.append({"regex": r"^(?:押)?\s*(大|小)\s*\d{1,9}\s*$"})
    return rules


def resolve_rules(config: GameConfig) -> Optional[list]:
    """config 显式配置优先于内置默认。"""
    if config.rules is not None:
        return config.rules
    return default_rules()


def build_client(config: GameConfig, app: DiceApp) -> DiceGatewayClient:
    return DiceGatewayClient(
        app_id=config.app_id,
        token=config.token,
        url=config.gateway_url,
        rules=resolve_rules(config),
        on_offer=app.on_offer,
        on_send_result=app.on_send_result,
        on_pin_expired=app.on_pin_expired,
        on_connected=app.on_connected,
        on_chat_changed=app.on_chat_changed,
        logger=logging.getLogger("disbo.gateway"),
    )
