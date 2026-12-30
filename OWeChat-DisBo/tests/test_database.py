# -*- coding: utf-8 -*-
"""钱包适配测试：扣款请求次数与建人重试。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from disbo.database import InsufficientCoins, PlayerNotFound, SharedWallet


class FakeClient:
    def __init__(self, missing=False, insufficient=False):
        self.missing = missing
        self.insufficient = insufficient
        self.ensured = 0
        self.adjusted = []

    def ensure_player(self, group: str, name: str) -> dict:
        self.ensured += 1
        self.missing = False
        return {"coins": 1000}

    def adjust_coins(self, group: str, name: str, delta: int, reason: str,
                     idempotency_key: str) -> int:
        self.adjusted.append((name, delta, reason, idempotency_key))
        if self.insufficient:
            raise InsufficientCoins("insufficient coins", 400)
        if self.missing:
            raise PlayerNotFound(f"player not found: {name}", 404)
        return 1000 + delta


def test_debit_sends_single_request_for_existing_player():
    client = FakeClient()
    wallet = SharedWallet(client)
    coins = asyncio_run(wallet.debit("g", "张三", 100, "disbo:bet:1"))
    assert coins == 900
    assert client.ensured == 0
    assert client.adjusted == [("张三", -100, "dice_bet", "disbo:bet:1")]


def test_debit_ensures_player_only_when_missing():
    client = FakeClient(missing=True)
    wallet = SharedWallet(client)
    coins = asyncio_run(wallet.debit("g", "张三", 100, "disbo:bet:1"))
    assert coins == 900
    assert client.ensured == 1
    assert len(client.adjusted) == 2


def test_debit_does_not_retry_on_insufficient_coins():
    client = FakeClient(insufficient=True)
    wallet = SharedWallet(client)
    try:
        asyncio_run(wallet.debit("g", "张三", 100, "disbo:bet:1"))
    except InsufficientCoins:
        pass
    else:
        raise AssertionError("InsufficientCoins 应向上抛出")
    assert client.ensured == 0
    assert len(client.adjusted) == 1


def asyncio_run(coro):
    import asyncio
    return asyncio.run(coro)
