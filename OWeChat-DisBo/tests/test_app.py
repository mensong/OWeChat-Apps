# -*- coding: utf-8 -*-
"""发送层测试：断线入待发队列、发送异常不向上抛。"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import FakeWallet, make_config, run

from disbo.app import DiceApp


class FakeClient:
    def __init__(self) -> None:
        self.connected = False
        self.sent: list = []
        self.error: Exception | None = None

    async def send(self, text: str, request_id: str = "",
                   dispatch_id: str = "") -> None:
        if self.error is not None:
            raise self.error
        self.sent.append((text, request_id))


def test_disconnected_message_is_flushed_after_reconnect():
    async def scenario():
        client = FakeClient()
        app = DiceApp(make_config(), client=client, wallet=FakeWallet())

        await app._send_text("群A", "hello")
        assert client.sent == []
        assert len(app._outbox) == 1

        client.connected = True
        app.on_connected(None)
        await asyncio.sleep(0.05)

        assert [text for text, _ in client.sent] == ["hello"]
        assert not app._outbox

    run(scenario())


def test_send_exception_is_not_raised():
    async def scenario():
        client = FakeClient()
        client.connected = True
        client.error = RuntimeError("connection closed")
        app = DiceApp(
            make_config(send_retry_attempts=1),
            client=client,
            wallet=FakeWallet(),
        )

        await app._send_text("群A", "boom")
        assert client.sent == []

    run(scenario())
