# -*- coding: utf-8 -*-
"""应用装配：网关客户端 + 调度器 + 存储。"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import Any

from handwechat_gateway_sdk import (
    ChatInfo,
    GatewayClient,
    GatewayContext,
    SendResult,
)
from handwechat_gateway_sdk.client import PinInfo

from .handler import OfferHandler
from .models import strip_group_count
from .rules import build_rules
from .scheduler import Scheduler
from .store import ReminderStore
from .web import WebServer

log = logging.getLogger("reminder.app")

DEFAULT_GATEWAY_URL = "ws://127.0.0.1:8100/api/v1/gateway/ws/app"


class ReminderApp:
    def __init__(self, config: dict[str, Any]) -> None:
        self.config = config
        self.store = ReminderStore(str(config["store_path"]))
        self.min_cron_interval_minutes = int(
            config.get("min_cron_interval_minutes", 15)
        )
        self.handler = OfferHandler(
            str(config["bot_name"]),
            self.store,
            min_cron_interval_minutes=self.min_cron_interval_minutes,
            chat_provider=self._current_chat,
        )
        configured_rules = config.get("rules")
        self.rules: list[dict] = (
            build_rules(str(config["bot_name"]))
            if configured_rules is None
            else list(configured_rules)
        )
        self.rules_source = "auto" if configured_rules is None else "config"
        self.merge_max_chars = int(config.get("merge_max_chars", 500))
        self.web_server = WebServer(
            self.store,
            host=str(config.get("web_host", "0.0.0.0")),
            port=int(config.get("web_port", 8200)),
            min_cron_interval_minutes=self.min_cron_interval_minutes,
        )
        self.client: GatewayClient | None = None
        self.scheduler: Scheduler | None = None

    async def run(self) -> None:
        log.info(
            "上报网关匹配规则 source=%s rules=%s",
            self.rules_source,
            self.rules,
        )
        self.client = GatewayClient(
            app_id=str(self.config["app_id"]),
            token=str(self.config.get("token", "")),
            url=str(self.config.get("gateway_url", DEFAULT_GATEWAY_URL)),
            rules=self.rules,
            on_offer=self.handler.handle,
            on_connected=self._on_connected,
            on_send_result=self._on_send_result,
            on_chat_changed=self._on_chat_changed,
            on_upstream_state=self._on_upstream_state,
        )
        self.scheduler = Scheduler(
            self.store,
            self.client,
            merge_max_chars=self.merge_max_chars,
            chat_provider=self._current_chat,
        )
        try:
            self.web_server.start()
        except OSError:
            log.exception("Web 管理界面启动失败（端口可能被占用），提醒功能继续运行")
        scheduler_task = asyncio.create_task(self.scheduler.run())
        try:
            await self.client.run()
        finally:
            scheduler_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await scheduler_task
            self.web_server.stop()

    def _current_chat(self) -> tuple[str, str | None]:
        context = getattr(self.client, "context", None)
        if context is None:
            return "", None
        return (
            strip_group_count(str(context.chat_title or "")),
            context.chat_type,
        )

    def _on_connected(self, pin: PinInfo | None) -> None:
        log.info(
            "已连上网关 app_id=%s pin=%s", self.config.get("app_id"), pin
        )

    def _on_send_result(self, result: SendResult) -> None:
        log.info(
            "发送回执 request_id=%s status=%s final=%s ok=%s part=%s/%s "
            "error=%s dispatch_id=%s offer_id=%s",
            result.request_id,
            result.status,
            result.final,
            result.ok,
            result.part_index,
            result.part_count,
            result.error,
            result.dispatch_id,
            result.offer_id,
        )
        if result.final and not result.ok:
            log.warning(
                "提醒发送最终失败 request_id=%s error=%s",
                result.request_id,
                result.error,
            )

    def _on_chat_changed(self, info: ChatInfo) -> None:
        log.info("当前聊天切换为 %s type=%s", info.chat_title, info.chat_type)

    def _on_upstream_state(self, context: GatewayContext) -> None:
        log.info(
            "微信上游状态 online=%s listener_running=%s attached=%s chat=%s upstream_connected=%s",
            context.online,
            context.listener_running,
            context.attached,
            context.chat_title,
            context.upstream_connected,
        )
