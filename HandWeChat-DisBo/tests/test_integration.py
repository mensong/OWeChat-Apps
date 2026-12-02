# -*- coding: utf-8 -*-
"""端到端测试：假网关 + 真实 SDK 客户端 + 假钱包。"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from websockets import serve

from helpers import FakeWallet, make_config, run

from disbo.app import DiceApp, build_client


def _welcome(pin=None) -> dict:
    return {
        "type": "welcome",
        "app_id": "dice-game",
        "protocol": 2,
        "heartbeat_seconds": 20,
        "pin": pin,
        "context": {
            "online": True,
            "listener_running": True,
            "attached": True,
            "chat_title": "测试群(3)",
            "chat_type": "group",
            "health_ok": True,
            "upstream_connected": True,
        },
    }


def _offer(offer_id: str, dispatch_id: str, message_id: str, content: str,
           sender: str = "张三", pinned: bool = False) -> dict:
    return {
        "type": "offer",
        "offer_id": offer_id,
        "dispatch_id": dispatch_id,
        "pinned": pinned,
        "deadline_ms": 1000,
        "pin": None,
        "message": {
            "id": message_id,
            "cursor": int(message_id),
            "sender": sender,
            "content": content,
            "received_at": "2026-11-30T22:00:00+08:00",
            "type": "text",
            "is_latest": True,
            "confidence": 1.0,
            "extra": {},
        },
        "response": [],
    }


class FrameReader:
    """按到达顺序缓存帧，按类型取用，避免丢弃先到的 send 帧。"""

    def __init__(self, ws) -> None:
        self.ws = ws
        self.buffer = []

    async def next(self, kind: str, timeout: float = 5.0) -> dict:
        deadline = time.monotonic() + timeout
        while True:
            for index, frame in enumerate(self.buffer):
                if frame.get("type") == kind:
                    return self.buffer.pop(index)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AssertionError(f"等待 {kind} 帧超时")
            raw = await asyncio.wait_for(self.ws.recv(), remaining)
            self.buffer.append(json.loads(raw))


async def _start_pair(config, wallet):
    connections: asyncio.Queue = asyncio.Queue()

    async def handler(ws) -> None:
        await connections.put(ws)
        try:
            await ws.wait_closed()
        except Exception:
            pass

    server = await serve(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    config.gateway_url = f"ws://127.0.0.1:{port}"

    app = DiceApp(config, wallet=wallet)
    app.engine.hooks.randint = lambda low, high: 5
    client = build_client(config, app)
    app.client = client
    task = asyncio.create_task(client.run())
    ws = await asyncio.wait_for(connections.get(), 5)
    hello = json.loads(await asyncio.wait_for(ws.recv(), 5))
    assert hello["type"] == "hello"
    assert hello["protocol"] == 2
    assert hello["app_id"] == "dice-game"
    return server, ws, app, client, task


async def _stop(server, ws, app, client, task) -> None:
    try:
        await client.stop()
    finally:
        try:
            await asyncio.wait_for(task, 5)
        except Exception:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        await app.engine.close()
        server.close()
        await server.wait_closed()


def test_full_round_over_sdk():
    async def scenario():
        config = make_config(
            bet_window_seconds=0.05,
            pin_hold_seconds=0.2,
        )
        wallet = FakeWallet({"张三": 500})
        server, ws, app, client, task = await _start_pair(config, wallet)
        try:
            reader = FrameReader(ws)
            await ws.send(json.dumps(_welcome(), ensure_ascii=False))
            await ws.send(json.dumps(
                _offer("o1", "d1", "1", "猜大小"), ensure_ascii=False
            ))

            decision = await reader.next("decision")
            assert decision["action"] == "consume"
            assert decision["pin"] is True
            assert decision["hold_seconds"] == 0.2
            start = await reader.next("send")
            assert "骰子猜大小开始" in start["text"]

            await ws.send(json.dumps(
                _offer("o2", "d2", "2", "大 100"), ensure_ascii=False
            ))
            decision = await reader.next("decision")
            assert decision["action"] == "consume"
            assert decision["pin"] is True
            bet = await reader.next("send")
            assert "下注【大】100" in bet["text"]
            assert wallet.balances["张三"] == 400

            result = await reader.next("send")
            assert "第 1 轮开奖" in result["text"]
            assert "【大】" in result["text"]
            assert "+100" in result["text"]
            assert "\n\n🎲 第 2 轮开始" in result["text"]
            assert wallet.balances["张三"] == 600

            end = await reader.next("send")
            assert "无人下注" in end["text"]
            unpin = await reader.next("unpin")
            assert unpin["type"] == "unpin"
        finally:
            await _stop(server, ws, app, client, task)

    run(scenario())


def test_recovery_after_restart():
    async def scenario():
        config = make_config(
            bet_window_seconds=0.05,
            pin_hold_seconds=0.2,
        )
        wallet = FakeWallet({"张三": 500})
        server, ws, app, client, task = await _start_pair(config, wallet)
        try:
            reader = FrameReader(ws)
            pin = {
                "app_id": "dice-game",
                "state": "betting",
                "expires_at": "2026-11-30T22:01:00+08:00",
                "hold_seconds": 0.2,
                "chat_title": "测试群(3)",
            }
            await ws.send(json.dumps(_welcome(pin), ensure_ascii=False))
            await ws.send(json.dumps(
                _offer("o1", "d1", "1", "大 100", pinned=True),
                ensure_ascii=False,
            ))

            decision = await reader.next("decision")
            assert decision["action"] == "consume"
            assert decision["pin"] is True
            recovered = await reader.next("send")
            assert "已恢复骰子游戏" in recovered["text"]
            bet = await reader.next("send")
            assert "下注【大】100" in bet["text"]
            assert wallet.balances["张三"] == 400
        finally:
            await _stop(server, ws, app, client, task)

    run(scenario())
