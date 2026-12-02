# -*- coding: utf-8 -*-
"""装配 GatewayClient。"""

from __future__ import annotations

import logging

from handwechat_gateway_sdk import GatewayClient, PinInfo

from .coins import ChatCoinService
from .handler import AntiRecallApp
from .wallet import DailyAwardStore, DatabaseWallet, WalletError

DEFAULT_URL = "ws://127.0.0.1:8100/api/v1/gateway/ws/app"

log = logging.getLogger(__name__)


def _setting(config: dict, key: str, default: int = 0) -> int | None:
    value = config.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        log.error("config %s must be a non-negative int, got %r", key, value)
        return None
    return value


def build_coin_service(config: dict) -> ChatCoinService | None:
    per = _setting(config, "chat_coins_per_message")
    cap = _setting(config, "chat_coins_daily_cap")
    penalty = _setting(config, "recall_penalty_coins")
    if per is None or cap is None or penalty is None:
        return None
    if per <= 0 and penalty <= 0:
        return None
    url = str(config.get("database_url") or "").strip()
    if not url:
        log.warning("chat coins enabled but database_url is empty; disabled")
        return None
    try:
        wallet = DatabaseWallet(url, token=str(config.get("database_token") or ""))
        daily = DailyAwardStore(
            config.get("chat_coins_db_path") or "data/chat_coins.db")
    except (WalletError, OSError, ValueError) as exc:
        log.error("chat coins disabled: %s", exc)
        return None
    return ChatCoinService(wallet, daily, per, cap, penalty)


def build_client(config: dict, handler: AntiRecallApp | None = None) -> GatewayClient:
    if handler is None:
        handler = AntiRecallApp(coins=build_coin_service(config))

    connected_once = False

    def on_connected(pin: PinInfo | None) -> None:
        nonlocal connected_once
        if connected_once:
            return
        connected_once = True
        log.info(
            "已连接网关 app_id=%s state=%s",
            config.get("app_id", ""),
            (pin.state if pin is not None else None) or "-",
        )

    client = GatewayClient(
        app_id=config["app_id"],
        token=config.get("token", ""),
        url=config.get("url") or DEFAULT_URL,
        # 防撤回需要看到全部消息才能记录历史，空规则表示全匹配
        rules=[],
        on_offer=handler.handle,
        on_connected=on_connected,
    )

    # 群标识不在 offer 里，只能从网关推送的上下文取当前聊天标题。
    handler.group_provider = _group_provider(client)
    return client


def _group_provider(client: GatewayClient):
    def current() -> str:
        context = client.context
        return context.chat_title if context is not None else ""

    return current
