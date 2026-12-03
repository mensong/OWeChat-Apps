# -*- coding: utf-8 -*-
"""网关接入应用：组合 SDK 客户端、去重路由与游戏引擎。

对接说明（对应《网关应用接入指南.md》）：
- 连接与握手、心跳、断线重连由 SDK GatewayClient 处理。
- hello 帧携带 rules 上报网关匹配规则（默认由引擎指令常量推导，
  config.json 的 rules 可整体覆盖），网关只把命中的消息询问到本应用，
  减少下游轮传；置顶期间网关绕过规则，全部消息仍会送达。
- pin / unpin 只能通过 decision 帧的 pin 字段表达：
  启动成功与游戏进行中的每次 consume -> pin=true（实测网关对不带 pin 的
  consume 不续期，显式续期保证长局不丢优先询问权）；
  offer 驱动的结束 -> consume + pin=false。
  定时器驱动的结束（超时）没有 offer 可回，无法主动 unpin，
  依赖置顶 TTL 自动到期（pin_hold_seconds > signup_timeout_seconds）。
- 所有回复走慢路径：先回 consume（不带 reply），再发 send 帧，
  按 request_id 对应回执，final failed 时重试。
- 接入文档的 offer.message 中没有群 ID 字段（上游为 OCR 通道，
  只跟踪当前聊天），群隔离键使用网关上下文的 chat_title。
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from dataclasses import dataclass
from typing import Optional

from handwechat_gateway_sdk import GatewayClient, PinInfo, SendResult
from handwechat_gateway_sdk.client import GatewayClientError

from .config import GameConfig
from .engine import (
    CMD_BEGIN,
    CMD_BAOSHU,
    CMD_END,
    CMD_HELP,
    CMD_JOIN,
    CMD_QUIT,
    CMD_START,
    EngineHooks,
    GameEngine,
)
from .router import OfferRouter


@dataclass
class _PendingSend:
    group_id: str
    text: str
    dispatch_id: str
    attempts_left: int


class NumBombApp:
    def __init__(self, config: GameConfig, client: GatewayClient) -> None:
        self.config = config
        self.client = client
        self.logger = logging.getLogger("numbomb.app")
        self._pending: dict = {}
        hooks = EngineHooks(
            send_text=self._send_text,
            pin_app=self._pin_app,
            unpin_app=self._unpin_app,
            logger=self.logger,
        )
        self.engine = GameEngine(config, hooks)
        self.router = OfferRouter(self.engine, config, self.logger)

    # ---------- SDK 回调 ----------

    async def on_offer(self, offer) -> object:
        group_id = self.current_group_id()
        return await self.router.handle_offer(offer, group_id)

    def on_send_result(self, result: SendResult) -> None:
        if result.request_id and result.request_id in self._pending:
            if not result.final:
                # queued 回执：等待最终结果，保留 pending 供失败重试
                return
            pending = self._pending.pop(result.request_id)
            if result.ok:
                self.logger.info(
                    "发送成功 group=%s request_id=%s text=%r",
                    pending.group_id,
                    result.request_id,
                    pending.text,
                )
                return
            self.logger.error(
                "发送失败 group=%s request_id=%s error=%s text=%r",
                pending.group_id,
                result.request_id,
                result.error,
                pending.text,
            )
            self._retry_send(pending)
            return
        # decision 的 response 未使用；其余回执仅记录
        if result.final and not result.ok:
            self.logger.error(
                "发送失败 request_id=%s offer_id=%s error=%s",
                result.request_id,
                result.offer_id,
                result.error,
            )

    def on_pin_expired(self, pin: PinInfo) -> None:
        active = self.engine.active_group_ids()
        if active:
            self.logger.warning(
                "置顶已到期 pin_state=%s，仍有进行中的游戏 group=%s；"
                "游戏将由本地超时兜底结束",
                pin.state,
                active,
            )
        else:
            self.logger.info("置顶已到期 pin_state=%s", pin.state)

    def on_connected(self, pin: Optional[PinInfo]) -> None:
        active = self.engine.active_group_ids()
        if active and pin is None:
            self.logger.warning(
                "重连后网关无置顶状态，进行中的游戏 group=%s 可能失去优先询问权，"
                "由本地超时兜底",
                active,
            )
        else:
            self.logger.info("已连接网关 pin=%s", pin)

    def current_group_id(self) -> str:
        context = self.client.context
        title = getattr(context, "chat_title", "") or ""
        return title or "default"

    # ---------- 引擎副作用 ----------

    async def _pin_app(self, group_id: str) -> bool:
        """置顶通过 decision(pin=true) 实现，协议无同步成功回执。

        这里只能校验网关连接状态；若未连接则视为 pin 失败。
        """
        if not self.client.connected:
            self.logger.error("网关未连接，无法置顶 group=%s", group_id)
            return False
        return True

    async def _unpin_app(self, group_id: str) -> None:
        """offer 驱动的结束由 decision(pin=false) 落实；
        定时器驱动的结束走到这里时没有 offer，只能依赖置顶 TTL 到期。
        """
        self.logger.info("请求取消置顶 group=%s（offer 驱动时随 decision 下发）", group_id)

    async def _send_text(self, group_id: str, text: str,
                         dispatch_id: str = "") -> None:
        pending = _PendingSend(
            group_id=group_id,
            text=text,
            dispatch_id=dispatch_id,
            attempts_left=max(1, self.config.send_retry_attempts),
        )
        request_id = self._new_request_id()
        try:
            await self.client.send(
                text, request_id=request_id, dispatch_id=dispatch_id
            )
        except GatewayClientError as exc:
            self.logger.warning(
                "发送入队失败 group=%s error=%s，转入后台重试 text=%r",
                group_id,
                exc,
                text,
            )
            self._retry_send(pending)
            return
        self._pending[request_id] = pending

    def _retry_send(self, pending: _PendingSend) -> None:
        if pending.attempts_left <= 1:
            self.logger.error(
                "发送重试耗尽 group=%s text=%r", pending.group_id, pending.text
            )
            return
        pending.attempts_left -= 1
        asyncio.get_running_loop().create_task(self._delayed_retry(pending))

    async def _delayed_retry(self, pending: _PendingSend) -> None:
        await asyncio.sleep(self.config.send_retry_backoff_seconds)
        request_id = self._new_request_id()
        try:
            await self.client.send(pending.text, request_id=request_id)
        except GatewayClientError as exc:
            self.logger.warning(
                "后台重试入队失败 group=%s error=%s", pending.group_id, exc
            )
            self._retry_send(pending)
            return
        self._pending[request_id] = pending

    @staticmethod
    def _new_request_id() -> str:
        return f"nbg-{uuid.uuid4().hex[:12]}"


def default_rules(config: GameConfig) -> list:
    """由引擎指令常量推导内置 hello.rules，避免规则与指令两处漂移。

    指令全部用 ^...$ 精确锚定；纯整数与报数前缀用于置顶丢失/到期后
    游戏仍存活的窗口期（如 idle_timeout > pin_hold），IDLE 下多余询问由
    引擎按无改动 rewrite 放行。
    """
    rules = [
        {"regex": rf"^{re.escape(cmd)}$"}
        for cmd in (CMD_START, CMD_END, CMD_JOIN, CMD_QUIT, CMD_BEGIN, CMD_HELP)
    ]
    if config.allow_baosu_prefix:
        rules.append({"regex": rf"^{re.escape(CMD_BAOSHU)}\s*\d+$"})
    rules.append({"regex": r"^\d+$"})
    return rules


def resolve_rules(config: GameConfig) -> Optional[list]:
    """返回 hello 实际上报的规则：config 显式配置优先于内置默认。"""
    if config.rules is not None:
        return config.rules
    return default_rules(config)


def build_client(config: GameConfig, app: NumBombApp) -> GatewayClient:
    """按接入文档组装 SDK 客户端。"""
    return GatewayClient(
        app_id=config.app_id,
        token=config.token,
        url=config.gateway_url,
        rules=resolve_rules(config),
        on_offer=app.on_offer,
        on_send_result=app.on_send_result,
        on_pin_expired=app.on_pin_expired,
        on_connected=app.on_connected,
        logger=logging.getLogger("numbomb.gateway"),
    )
