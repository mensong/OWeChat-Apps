"""端到端联调：真实 HTTP + 临时 SQLite，3 个用户完整流程。"""
from __future__ import annotations

import asyncio
import sys
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(REPO / "HandWeChat-Database"))

from handwechat_database.config import AppAccount  # noqa: E402
from handwechat_database.server import build_server  # noqa: E402
from handwechat_database.service import DatabaseService  # noqa: E402
from handwechat_database.store import Store  # noqa: E402

from handwechat_gateway_sdk import Offer  # noqa: E402
from stock_game.config import AppConfig  # noqa: E402
from stock_game.db_client import DbClient  # noqa: E402
from stock_game.market import MarketEngine  # noqa: E402
from stock_game.rate_limit import RateLimiter  # noqa: E402
from stock_game.session import StockSession  # noqa: E402
from stock_game.universe import Universe  # noqa: E402

TOKEN = "e2e-token"
CHAT = "测试群(32)"
GROUP = "测试群"


def make_offer(text: str, sender: str, seq: int) -> Offer:
    return Offer.from_payload({
        "offer_id": f"o-{seq}",
        "dispatch_id": f"e2e-{seq}",
        "deadline_ms": 5000,
        "message": {"content": text, "sender": sender,
                    "chat_title": CHAT},
        "response": [],
    })


def text_of(decision) -> str:
    return "\n".join(item.text or "" for item in decision.response or ())


def ensure(condition, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def main() -> int:
    universe = Universe.load(ROOT / "universe.example.json")
    with tempfile.TemporaryDirectory() as tmp:
        store = Store(Path(tmp) / "e2e.db", settings={
            "initial_coins": 200, "charm_base": 10.0,
            "charm_decay_period_days": 7, "charm_decay_rate": 0.1})
        service = DatabaseService(store, [
            AppAccount("stock-game", TOKEN,
                       frozenset({"stock", "economy"})),
        ], tx_idle_seconds=30)
        server = build_server("127.0.0.1", 0, service)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_address[1]}"

        config = AppConfig(database_url=base, database_token=TOKEN,
                           database_timeout_seconds=3.0)
        db = DbClient(base, TOKEN, 3.0)
        market = MarketEngine(universe)
        session = StockSession(config, universe, db, market,
                               limiter=RateLimiter(window_seconds=0.0))
        session.attach(SimpleNamespace(
            context=SimpleNamespace(chat_title=CHAT)))

        seq = 0

        def send(text: str, sender: str) -> str:
            nonlocal seq
            seq += 1
            decision = asyncio.run(
                session.on_offer(make_offer(text, sender, seq)))
            return text_of(decision)

        try:
            users = ["张三", "李四", "王五"]
            for user in users:
                reply = send("资产", user)
                ensure("启动资金" in reply, f"{user} 首次使用未发启动金币：{reply}")
            for user in users:
                account = db.account(GROUP, user)
                ensure(account["player"]["coin_cents"] == 320000,
                       f"{user} 余额错误：{account}")
            print("开户：3 人首次指令自动开户，各 3200 金币")

            reply = send("买入F001-10", "张三")
            ensure("买入成功" in reply, reply)
            position = db.account(GROUP, "张三")["positions"][0]
            ensure(position["qty"] == 10, position)

            reply = send("买入F002-20", "李四")
            ensure("买入成功" in reply, reply)
            print("交易：张三买入 F001×10，李四买入 F002×20")

            reply = send("注册公司云岭奶茶", "张三")
            ensure("注册成功" in reply, reply)
            company = db.companies(GROUP)["companies"][0]
            ensure(company["code"] == "C001", company)
            ensure(company["cash_cents"] == 30000, company)
            print(f"公司：{company['code']} {company['name']} 现金 300 金币")

            reply = send("买入C001-5", "王五")
            ensure("买入成功" in reply, reply)
            detail = db.company(GROUP, "C001")["company"]
            ensure(detail["float_shares"] == 395, detail)
            print("公司股票：王五买入 C001×5，流通股 395")

            settled = db.settle_company(
                GROUP, "C001", "2026-12-03-23", 3000,
                f"company:settle:{GROUP}:C001:2026-12-03-23",
                "2026-12-03T23:00:00+08:00")
            result = settled["result"]
            ensure(result["dividend_cents"] == 600, result)
            ensure(result["salary_cents"] == 300, result)
            owner = db.account(GROUP, "张三")
            ensure(owner["player"]["coin_cents"] == 260150, owner)
            print("结算：利润 30 金币 → 现金 323.40，老板余额 2601.50 金币")

            reply = send("卖出C001-600", "张三")
            ensure("卖出成功" in reply, reply)
            ensure("老板股 600 股" in reply, reply)
            detail = db.company(GROUP, "C001")["company"]
            ensure(detail["owner_shares"] == 0, detail)
            ensure(detail["float_shares"] == 995, detail)
            print("卖出：张三无流通股，600 股全部从老板股扣")

            reply = send("资产", "张三")
            ensure("总资产" in reply, reply)
            print("资产：\n" + reply)

            health = db.health()
            ensure(health["stock_trades"] >= 3, health)
            ensure(health["companies"] == 1, health)
            ensure(health["stock_welcome"] == 3, health)
            print(f"健康：{health}")
            print("E2E 通过")
            return 0
        finally:
            server.shutdown()
            server.server_close()
            service.close()


if __name__ == "__main__":
    raise SystemExit(main())
