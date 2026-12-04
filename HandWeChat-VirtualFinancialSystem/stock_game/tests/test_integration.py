"""会话集成测试：mock 数据库，覆盖开户、买入、降级与限频。"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from handwechat_gateway_sdk import Offer

from stock_game.config import AppConfig
from stock_game.db_client import DbUnavailable
from stock_game.market import MarketEngine
from stock_game.rate_limit import RateLimiter
from stock_game.session import StockSession
from stock_game.universe import Stock, Universe

CHAT = "公司群(32)"
GROUP = "公司群"


def make_universe() -> Universe:
    return Universe([
        Stock(code="MOCK001", name="云岭白酒", industry="白酒",
              base_price_cents=1050, volatility=0.002, beta=1.1,
              gamma=1.0, shares=1000000),
    ], ["白酒"])


def make_offer(text: str, dispatch: str = "d1", sender: str = "张三") -> Offer:
    return Offer.from_payload({
        "offer_id": f"o-{dispatch}",
        "dispatch_id": dispatch,
        "deadline_ms": 5000,
        "message": {"content": text, "sender": sender,
                    "chat_title": CHAT},
        "response": [{"id": "r1", "app": "other", "text": "已有"}],
    })


class FakeDb:
    def __init__(self):
        self.coins_cents = 20000
        self.welcome_granted = False
        self.positions: list[dict] = []
        self.adjust_calls = 0
        self.ensure_calls = 0
        self.trade_calls: list[dict] = []
        self.trades_today = 0
        self.down = False
        self.companies_list: list[dict] = []

    def _guard(self):
        if self.down:
            raise DbUnavailable("down")

    def ensure_player(self, group, name, ts):
        self._guard()
        return {"player": {"name": name}}

    def ensure_account(self, group, name, ts=None):
        self._guard()
        self.ensure_calls += 1
        return self.account(group, name)

    def adjust_coins(self, group, name, delta, reason, key, ts):
        self._guard()
        self.adjust_calls += 1
        self.coins_cents += delta * 100
        self.welcome_granted = True
        return {"coins": self.coins_cents // 100}

    def account(self, group, name):
        self._guard()
        return {
            "player": {"name": name, "coins": self.coins_cents // 100,
                       "coin_cents": self.coins_cents},
            "positions": list(self.positions),
            "welcome_granted": self.welcome_granted,
            "coin_rank": 1,
            "trades_today": self.trades_today,
        }

    def accounts(self, group):
        self._guard()
        data = self.account(group, "张三")
        return {"accounts": [{"name": "张三",
                              "coin_cents": data["player"]["coin_cents"],
                              "positions": data["positions"]}]}

    def trade(self, group, name, code, side, qty, price_cents, dispatch_id,
              key, ts):
        self._guard()
        self.trade_calls.append({"code": code, "side": side, "qty": qty,
                                 "price_cents": price_cents, "key": key})
        amount = qty * price_cents
        if side == "buy":
            self.coins_cents -= amount
            self.positions = [{"code": code, "qty": qty,
                               "cost_cents": amount}]
            position = self.positions[0]
        else:
            self.coins_cents += amount
            position = None
        return {"trade": {"side": side, "qty": qty,
                          "price_cents": price_cents,
                          "amount_cents": amount},
                "player": {"coins": self.coins_cents // 100,
                           "coin_cents": self.coins_cents},
                "position": position}

    def snapshot_ranks(self, group, rows, ts):
        self._guard()
        self.rank_rows = rows
        return {"saved": len(rows)}

    def ranks(self, group, limit):
        self._guard()
        return {"entries": []}

    def companies(self, group, active_only=False):
        self._guard()
        return {"companies": self.companies_list}

    def company(self, group, code):
        self._guard()
        for company in self.companies_list:
            if company["code"] == code:
                return {"company": company}
        raise AssertionError(code)

    def register_company(self, group, owner, name, key, ts):
        self._guard()
        company = {"code": "C0001", "name": name, "owner": owner,
                   "price_cents": 100, "cash_cents": 30000,
                   "owner_shares": 600, "float_shares": 400,
                   "total_shares": 1000, "status": "active",
                   "market_cap_cents": 100000}
        self.companies_list.append(company)
        return {"company": company}

    def settle_company(self, *args, **kwargs):
        self._guard()
        return {"ok": True}

    def delist_company(self, *args, **kwargs):
        self._guard()
        return {"liquidated": []}


def make_session(db, *, chat: str = CHAT) -> StockSession:
    config = AppConfig()
    session = StockSession(config, make_universe(), db,
                           MarketEngine(make_universe()),
                           limiter=RateLimiter(window_seconds=0.0))
    session.attach(SimpleNamespace(
        context=SimpleNamespace(chat_title=chat)))
    return session


def run(session, offer) -> object:
    return asyncio.run(session.on_offer(offer))


def text_of(decision) -> str:
    return "\n".join(item.text or "" for item in decision.response or ())


def test_first_command_opens_account_and_grants_welcome_once():
    db = FakeDb()
    session = make_session(db)
    decision = run(session, make_offer("行情", "d1"))
    assert decision.action == "consume"
    assert db.adjust_calls == 1
    assert "赠送 1000 金币启动资金" in text_of(decision)
    # 保留已有 response 项
    assert decision.response[0].id == "r1"

    decision = run(session, make_offer("行情", "d2"))
    assert db.adjust_calls == 1
    assert "启动资金" not in text_of(decision)


def test_help_does_not_open_account():
    db = FakeDb()
    session = make_session(db)
    run(session, make_offer("炒股帮助", "d1"))
    assert db.adjust_calls == 0
    assert db.ensure_calls == 0


def test_duplicate_dispatch_is_ignored():
    db = FakeDb()
    session = make_session(db)
    run(session, make_offer("行情", "same"))
    decision = run(session, make_offer("行情", "same"))
    assert decision.action == "rewrite"
    assert db.adjust_calls == 1


def test_buy_uses_fee_adjusted_price():
    db = FakeDb()
    db.coins_cents = 120000
    db.welcome_granted = True
    session = make_session(db)
    decision = run(session, make_offer("买入 MOCK001 10", "d1"))
    assert decision.action == "consume"
    assert db.trade_calls == [{
        "code": "MOCK001", "side": "buy", "qty": 10,
        "price_cents": 1056,
        "key": f"stock:trade:{GROUP}:d1"}]
    assert "买入成功" in text_of(decision)


def test_trade_limits_amount_and_count():
    db = FakeDb()
    db.coins_cents = 120000
    db.welcome_granted = True
    session = make_session(db)
    decision = run(session, make_offer("买入 MOCK001 10000", "d1"))
    assert "不能超过" in text_of(decision)
    assert db.trade_calls == []

    db.trades_today = 50
    decision = run(session, make_offer("买入 MOCK001 1", "d2"))
    assert "今日交易已达" in text_of(decision)


def test_database_down_degrades():
    db = FakeDb()
    db.down = True
    session = make_session(db)
    decision = run(session, make_offer("持仓", "d1"))
    assert decision.action == "consume"
    assert "暂不可用" in text_of(decision)


def test_unknown_message_is_rewritten():
    db = FakeDb()
    session = make_session(db)
    decision = run(session, make_offer("今天吃什么", "d1"))
    assert decision.action == "rewrite"
    assert decision.response is None


def test_rate_limit_replies():
    db = FakeDb()
    session = make_session(db)
    session.limiter = RateLimiter()
    run(session, make_offer("行情", "d1"))
    decision = run(session, make_offer("行情", "d2"))
    assert "操作太快" in text_of(decision)


def test_quote_and_help():
    db = FakeDb()
    session = make_session(db)
    assert "指数" in text_of(run(session, make_offer("行情", "d1")))
    before = db.ensure_calls
    assert "模拟炒股" in text_of(run(session, make_offer("炒股帮助", "d2")))
    assert db.ensure_calls == before


def test_register_company_flow():
    db = FakeDb()
    db.coins_cents = 120000
    db.welcome_granted = True
    session = make_session(db)
    decision = run(session, make_offer("注册公司 云岭奶茶", "d1"))
    assert "注册成功" in text_of(decision)
    assert db.companies_list[0]["code"] == "C0001"


def test_rank_snapshot():
    db = FakeDb()
    db.welcome_granted = True
    session = make_session(db)
    decision = run(session, make_offer("排行", "d1"))
    assert "排行" in text_of(decision)
    assert db.rank_rows[0]["name"] == "张三"
