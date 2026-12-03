# -*- coding: utf-8 -*-
"""接入适配层测试：去重（用例 13）、决策帧、发送重试。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import asyncio

from helpers import FakeHooks, make_config, make_engine, make_offer
from numbomb.app import NumBombApp, _PendingSend
from numbomb.router import OfferRouter

try:
    from handwechat_gateway_sdk import GatewayClientError
except ImportError:
    from handwechat_gateway_sdk.client import GatewayClientError


class FakeGatewayClient:
    """模拟 SDK 客户端：记录 send 帧，可控制连接状态。"""

    def __init__(self, connected: bool = True):
        self.connected = connected
        self.context = None
        self.frames = []  # [(request_id, text)]

    async def send(self, text: str, request_id: str = "", dispatch_id: str = ""):
        if not self.connected:
            raise GatewayClientError("网关未连接")
        self.frames.append((request_id, text))


class FakeClockApp(NumBombApp):
    """跳过回执等待逻辑，直接记录发送。"""

    async def _send_text(self, group_id: str, text: str,
                         dispatch_id: str = "") -> None:
        await self.client.send(
            text, request_id=self._new_request_id(),
            dispatch_id=dispatch_id,
        )


def _make_router(hooks: FakeHooks = None, group: str = "群A"):
    hooks = hooks or FakeHooks(bomb=66)
    config = make_config()
    engine = make_engine(config, hooks)
    router = OfferRouter(engine, config, logging_logger())
    return hooks, engine, router, group


def logging_logger():
    import logging

    return logging.getLogger("test")


def test_13_dedup_same_msgid():
    """用例 13：同一 msgId 重复投递只处理一次。"""
    hooks, engine, router, group = _make_router()
    offer = make_offer("启动数字炸弹", msg_id="128")

    first = asyncio.run(router.handle_offer(offer, group))
    assert first.action == "consume"
    assert first.pin is True
    assert len(hooks.sent) == 1

    # 同一 msgId 再次投递：不处理
    second = asyncio.run(router.handle_offer(offer, group))
    assert second.action == "rewrite"
    assert len(hooks.sent) == 1

    # 不同 msgId：正常处理
    third = asyncio.run(router.handle_offer(make_offer("报名", msg_id="129"), group))
    assert third.action == "consume"
    assert len(hooks.sent) == 2


def test_router_rewrite_unrelated_messages():
    """无关消息按无改动 rewrite 放行，不发送任何回复。"""
    hooks, engine, router, group = _make_router()
    decision = asyncio.run(router.handle_offer(make_offer("今天天气不错"), group))
    assert decision.action == "rewrite"
    assert decision.pin is None
    assert hooks.sent == []


def test_router_decision_state_and_hold():
    """consume 决策携带 state 与 pin_hold_seconds。"""
    hooks, engine, router, group = _make_router()
    decision = asyncio.run(router.handle_offer(make_offer("启动数字炸弹"), group))
    assert decision.action == "consume"
    assert decision.state == "SIGNUP"
    assert decision.hold_seconds == 720.0


def test_app_offers_via_fake_client():
    """NumBombApp 走通 offer -> decision -> send 帧链路。"""
    client = FakeGatewayClient(connected=True)
    config = make_config()
    app = FakeClockApp(config, client)
    app.current_group_id = lambda: "群A"

    decision = asyncio.run(app.on_offer(make_offer("启动数字炸弹")))
    assert decision.action == "consume"
    assert decision.pin is True
    assert client.frames and client.frames[0][1].startswith("数字炸弹已启动！")

    decision = asyncio.run(app.on_offer(make_offer("报名", sender="李四", msg_id="2")))
    assert decision.action == "consume"
    assert "【李四】 报名成功，当前报名人数：1。" in client.frames[-1][1]


def test_app_pin_fails_when_disconnected():
    """网关未连接时启动失败（用例 14 的接入层路径）。"""
    client = FakeGatewayClient(connected=False)
    config = make_config(send_retry_attempts=1, send_retry_backoff_seconds=0.0)
    app = NumBombApp(config, client)
    app.current_group_id = lambda: "群A"

    async def scenario():
        decision = await app.on_offer(make_offer("启动数字炸弹"))
        assert decision.action == "consume"
        assert decision.pin is None
        # 发送失败转入后台重试，重试耗尽后无帧发出
        await asyncio.sleep(0.05)
        assert client.frames == []
        assert app.engine.get_state("群A").status == "IDLE"

    asyncio.run(scenario())


def test_send_retry_on_final_failure():
    """send 回执先 queued 后 final failed 时按配置重试。"""
    client = FakeGatewayClient(connected=True)
    config = make_config(send_retry_attempts=3, send_retry_backoff_seconds=0.0)
    app = NumBombApp(config, client)
    app.current_group_id = lambda: "群A"

    async def wait():
        pending = _PendingSend(
            group_id="群A", text="测试", dispatch_id="", attempts_left=3
        )
        app._retry_send(pending)
        # backoff=0，等后台重试任务完成
        await asyncio.sleep(0.05)
        from handwechat_gateway_sdk import SendResult

        # 第一次入队成功
        assert len(client.frames) == 1
        request_id = client.frames[0][0]
        # queued 回执：保留 pending
        app.on_send_result(
            SendResult(
                request_id=request_id,
                status="queued",
                ok=True,
                final=False,
            )
        )
        assert request_id in app._pending
        # 最终失败：触发重试
        app.on_send_result(
            SendResult(
                request_id=request_id,
                status="failed",
                ok=False,
                final=True,
                error="upstream offline",
            )
        )
        await asyncio.sleep(0.05)
        # 重试后再次入队
        assert len(client.frames) == 2
        assert client.frames[1][1] == "测试"

    asyncio.run(wait())


def test_send_final_success_clears_pending():
    """queued + final success 后 pending 清空，不再重试。"""
    client = FakeGatewayClient(connected=True)
    config = make_config(send_retry_attempts=3, send_retry_backoff_seconds=0.0)
    app = NumBombApp(config, client)
    app.current_group_id = lambda: "群A"

    async def wait():
        pending = _PendingSend(
            group_id="群A", text="测试", dispatch_id="", attempts_left=3
        )
        app._retry_send(pending)
        await asyncio.sleep(0.05)
        from handwechat_gateway_sdk import SendResult

        assert len(client.frames) == 1
        request_id = client.frames[0][0]
        app.on_send_result(
            SendResult(
                request_id=request_id,
                status="queued",
                ok=True,
                final=False,
            )
        )
        app.on_send_result(
            SendResult(
                request_id=request_id,
                status="success",
                ok=True,
                final=True,
            )
        )
        assert request_id not in app._pending
        assert len(client.frames) == 1

    asyncio.run(wait())


def test_send_retry_exhausted_logs_and_stops():
    """重试耗尽后不再重试。"""
    client = FakeGatewayClient(connected=True)
    config = make_config(send_retry_attempts=1, send_retry_backoff_seconds=0.0)
    app = NumBombApp(config, client)

    pending = _PendingSend(group_id="群A", text="测试", dispatch_id="", attempts_left=1)
    app._retry_send(pending)

    async def wait():
        await asyncio.sleep(0.05)
        assert client.frames == []

    asyncio.run(wait())
