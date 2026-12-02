# -*- coding: utf-8 -*-
"""本地假网关：不用微信就能联调大富翁指令流。

用法（在项目根目录）：

    python scripts/fake_gateway.py             # 跑一遍内置剧本
    python scripts/fake_gateway.py --interactive
    python scripts/fake_gateway.py --board      # 同时生成棋盘图
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import websockets  # noqa: E402

from handwechat_gateway_sdk import GatewayClient  # noqa: E402

from monopoly.config import AppConfig  # noqa: E402
from monopoly.session import MonopolySession  # noqa: E402
from monopoly.store import StateStore  # noqa: E402

DEFAULT_SCRIPT = [
    ("开始大富翁", "张三"),
    ("加", "李四"),
    ("开始大富翁", "张三"),
    ("看", "张三"),
    ("摇", "张三"),
    ("过", "张三"),
    ("完", "张三"),
    ("摇", "李四"),
    ("产", "李四"),
    ("帮", "张三"),
    ("结束大富翁", "张三"),
]


class FakeGateway:
    def __init__(self, chat_title: str) -> None:
        self.chat_title = chat_title
        self.socket = None
        self.pending: dict[str, asyncio.Future] = {}
        self.connected = asyncio.Event()
        self.sent: list[str] = []
        self.count = 0

    async def handler(self, socket) -> None:
        self.socket = socket
        async for raw in socket:
            try:
                frame = json.loads(raw)
            except ValueError:
                continue
            kind = frame.get("type")
            if kind == "hello":
                await socket.send(
                    json.dumps(
                        {
                            "type": "welcome",
                            "app_id": frame.get("app_id"),
                            "protocol": 2,
                            "heartbeat_seconds": 20,
                            "pin": None,
                            "context": {
                                "online": True,
                                "listener_running": True,
                                "attached": True,
                                "chat_title": self.chat_title,
                                "chat_type": "group",
                                "health_ok": True,
                                "upstream_connected": True,
                            },
                        },
                        ensure_ascii=False,
                    )
                )
                self.connected.set()
            elif kind == "decision":
                future = self.pending.pop(frame.get("offer_id"), None)
                if future is not None and not future.done():
                    future.set_result(frame)
            elif kind == "send":
                self.sent.append(frame.get("text") or "")
                image = frame.get("image")
                if image:
                    self.sent.append(f"[图片 {image.get('name')}]")
            elif kind == "ping":
                await socket.send(json.dumps({"type": "pong"}))

    async def ask(self, content: str, sender: str) -> dict:
        if self.socket is None:
            raise RuntimeError("应用还没有连接")
        self.count += 1
        offer_id = f"o-{self.count}"
        payload = {
            "type": "offer",
            "offer_id": offer_id,
            "dispatch_id": f"d-{self.count}",
            "pinned": True,
            "deadline_ms": 800,
            "pin": None,
            "message": {
                "id": str(self.count),
                "cursor": self.count,
                "sender": sender,
                "content": content,
                "type": "text",
                "is_latest": True,
                "confidence": 1.0,
                "extra": {},
            },
            "response": [],
        }
        future = asyncio.get_running_loop().create_future()
        self.pending[offer_id] = future
        await self.socket.send(json.dumps(payload, ensure_ascii=False))
        return await asyncio.wait_for(future, timeout=5)


def format_decision(frame: dict) -> str:
    action = frame.get("action")
    pin = frame.get("pin")
    parts: list[str] = [f"action={action}"]
    if pin is not None:
        parts.append(f"pin={pin}")
    if frame.get("state"):
        parts.append(f"state={frame['state']}")
    lines = [
        str(item.get("text"))
        for item in frame.get("response") or []
        if item.get("text")
    ]
    head = "，".join(parts)
    body = "\n".join(f"  | {line}" for line in lines)
    return f"[{head}]\n{body}" if body else f"[{head}]"


async def run_script(gateway: FakeGateway, interactive: bool) -> None:
    if interactive:
        print("输入格式：昵称:内容，空行退出")
        while True:
            try:
                line = (await asyncio.to_thread(input, "> ")).strip()
            except (EOFError, KeyboardInterrupt):
                break
            if not line:
                break
            if ":" not in line:
                print("格式应为 昵称:内容")
                continue
            sender, content = line.split(":", 1)
            reply = await gateway.ask(content.strip(), sender.strip())
            print(format_decision(reply))
        return

    for content, sender in DEFAULT_SCRIPT:
        print(f"\n{sender}: {content}")
        reply = await gateway.ask(content, sender)
        print(format_decision(reply))
        await asyncio.sleep(0.05)


async def main() -> int:
    parser = argparse.ArgumentParser(description="大富翁本地假网关")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8110)
    parser.add_argument("--chat", default="大富翁测试群")
    parser.add_argument("--interactive", action="store_true")
    parser.add_argument("--board", action="store_true", help="生成棋盘图")
    args = parser.parse_args()

    config = AppConfig(
        gateway_url=f"ws://{args.host}:{args.port}/api/v1/gateway/ws/app",
        board_image=args.board,
        turn_timeout_seconds=0,
    )
    store = StateStore(ROOT / "data" / "fake_games.json")
    session = MonopolySession(config, store)
    client = GatewayClient(
        app_id=config.app_id,
        token=config.token,
        url=config.gateway_url,
        rules=[
            {"keywords": ["大富翁"]},
            {"regex": r"大\s*富\s*翁"},
            {"regex": r"^\s*(加|摇|买|过|完|保|卡|看|产|帮)\s*[。，！？.!?]*\s*$"},
            {"regex": r"^\s*(建|押|赎|契)\s*\S*\s*[。，！？.!?]*\s*$"},
        ],
        on_offer=session.on_offer,
        on_connected=session.on_connected,
        on_pin_expired=session.on_pin_expired,
        on_send_result=session.on_send_result,
        on_chat_changed=session.on_chat_changed,
    )
    session.attach(client)

    gateway = FakeGateway(args.chat)
    async with websockets.serve(gateway.handler, args.host, args.port):
        task = asyncio.create_task(client.run())
        await asyncio.wait_for(gateway.connected.wait(), timeout=5)
        try:
            await run_script(gateway, args.interactive)
            if args.board:
                await asyncio.sleep(1.0)
        finally:
            session.close()
            await client.stop()
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
            if gateway.sent:
                print("\n主动发送：")
                for line in gateway.sent:
                    print(f"  > {line}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
