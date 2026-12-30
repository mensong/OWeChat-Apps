# -*- coding: utf-8 -*-
"""聊天金币服务测试。"""

from datetime import datetime, timedelta

from anti_recall.coins import ChatCoinService
from anti_recall.wallet import DailyAwardStore, WalletError

NOW = datetime(2026, 12, 1, 12, 0, 0)


class FakeWallet:
    def __init__(self, balances=None):
        self.balances = dict(balances or {})
        self.ensured = []
        self.adjustments = []

    def ensure_player(self, group, name, ts=None):
        self.ensured.append((group, name))
        self.balances.setdefault((group, name), 200)
        return {"coins": self.balances[(group, name)]}

    def get_player(self, group, name):
        if (group, name) not in self.balances:
            return None
        return {"coins": self.balances[(group, name)]}

    def adjust_coins(self, group, name, delta, reason, ts=None):
        self.balances[(group, name)] = (self.balances.get((group, name), 0)
                                        + delta)
        self.adjustments.append((group, name, delta, reason))
        return {"coins": self.balances[(group, name)]}


def make_service(tmp_path, wallet=None, per=10, cap=500, penalty=100):
    daily = DailyAwardStore(tmp_path / "daily.db")
    service = ChatCoinService(wallet or FakeWallet(), daily, per, cap, penalty,
                              background=False, clock=lambda: NOW)
    return service, daily


def test_award_once_and_normalize_group(tmp_path):
    wallet = FakeWallet()
    service, daily = make_service(tmp_path, wallet)

    service.submit_award("888 种田大队（32人）", "张三", "你好", NOW)

    assert wallet.adjustments == [("888种田大队", "张三", 10, "chat")]
    assert daily.get("888种田大队", "2026-12-01", "张三") == 10


def test_daily_cap_fills_remainder_then_stops(tmp_path):
    wallet = FakeWallet()
    service, daily = make_service(tmp_path, wallet, cap=500)
    daily.add("888种田大队", "2026-12-01", "张三", 495)

    service.submit_award("888种田大队", "张三", "补齐", NOW)
    assert wallet.adjustments[-1][2] == 5

    service.submit_award("888种田大队", "张三", "再发",
                         NOW + timedelta(seconds=10))
    assert len(wallet.adjustments) == 1


def test_zero_per_message_disables_awards(tmp_path):
    wallet = FakeWallet()
    service, _ = make_service(tmp_path, wallet, per=0)

    service.submit_award("群", "张三", "你好", NOW)

    assert wallet.ensured == []


def test_ignored_sender_and_empty_group_are_skipped(tmp_path):
    wallet = FakeWallet()
    service, _ = make_service(tmp_path, wallet)

    service.submit_award("群", "我", "你好", NOW)
    service.submit_award("", "张三", "你好", NOW)

    assert wallet.ensured == []


def test_same_content_within_five_seconds_awarded_once(tmp_path):
    wallet = FakeWallet()
    service, _ = make_service(tmp_path, wallet)

    service.submit_award("群", "张三", "水一贴", NOW)
    service.submit_award("群", "张三", "水一贴",
                         NOW + timedelta(seconds=4))
    assert len(wallet.adjustments) == 1

    service.submit_award("群", "张三", "水一贴",
                         NOW + timedelta(seconds=6))
    assert len(wallet.adjustments) == 2


def test_penalty_deducts_at_most_balance(tmp_path):
    wallet = FakeWallet({("群", "张三"): 30})
    service, _ = make_service(tmp_path, wallet)

    service.submit_penalty("群", "张三", NOW)

    assert wallet.adjustments == [("群", "张三", -30, "recall_penalty")]


def test_penalty_skips_missing_or_empty_balance(tmp_path):
    wallet = FakeWallet()
    service, _ = make_service(tmp_path, wallet)
    wallet.balances[("群", "王五")] = 0

    service.submit_penalty("群", "李四", NOW)
    service.submit_penalty("群", "王五", NOW)

    assert wallet.adjustments == []


def test_zero_penalty_disables_penalty(tmp_path):
    wallet = FakeWallet({("群", "张三"): 100})
    service, _ = make_service(tmp_path, wallet, penalty=0)

    service.submit_penalty("群", "张三", NOW)

    assert wallet.adjustments == []


def test_wallet_error_is_swallowed(tmp_path):
    class BrokenWallet(FakeWallet):
        def adjust_coins(self, *args, **kwargs):
            raise WalletError("down")

    service, daily = make_service(tmp_path, BrokenWallet())

    service.submit_award("群", "张三", "你好", NOW)

    assert daily.get("群", "2026-12-01", "张三") == 0
