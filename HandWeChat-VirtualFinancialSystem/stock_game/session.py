"""群内会话：指令路由、行情取价、数据库调用与回复。"""
from __future__ import annotations

import asyncio
import contextvars
import logging
import time
from typing import Optional

from handwechat_gateway_sdk import (ChatInfo, Decision, Offer, PinInfo,
                                    ResponseItem)

from . import company as company_rules
from . import replies
from .commands import Command, parse_command
from .config import AppConfig
from .db_client import DbClient, DbError, DbUnavailable
from .idempotency import register_key, settle_key, trade_key, welcome_key
from .market import MarketEngine
from .rate_limit import RateLimiter
from .universe import Universe
from .util import fmt_coins, normalize_name, normalize_title, now_iso, today

LOG = logging.getLogger("stock_game.session")
_DB_TIME = contextvars.ContextVar("stock_db_time", default=0.0)

HELP_TEXT = "\n".join([
    "【模拟炒股 · 指令】",
    "行情 / 行情 代码：看指数与个股",
    "买入 代码 数量：按市价买入",
    "卖出 代码 数量：按市价卖出",
    "持仓 / 资产：查看持仓与总资产",
    "排行 10：总资产排行榜",
    "注册公司 名称：500 金币开虚拟公司",
    "公司列表 / 我的公司 / 公司详情 C0001",
    "",
    "首次发送任意炒股指令会自动开户，并赠送启动金币。",
    "规则：买入加价 0.5%，卖出减价 0.5%；每笔成交额上限 5000 金币。",
])


class StockSession:
    def __init__(self, config: AppConfig, universe: Universe, db: DbClient,
                 market: MarketEngine, limiter: Optional[RateLimiter] = None,
                 logger: Optional[logging.Logger] = None):
        self.config = config
        self.universe = universe
        self.db = db
        self.market = market
        self.limiter = limiter or RateLimiter()
        self.logger = logger or LOG
        self.client = None
        self._last_chat = ""
        self._seen: dict[str, None] = {}
        self._opened: set[tuple[str, str]] = set()
        self._settled: set[tuple[str, str, str]] = set()

    # ---------- gateway callbacks ----------

    def attach(self, client) -> None:
        self.client = client

    def current_chat(self) -> str:
        context = getattr(self.client, "context", None)
        title = normalize_title(getattr(context, "chat_title", "") or "")
        return title or self._last_chat

    def on_connected(self, pin: Optional[PinInfo]) -> None:
        context = getattr(self.client, "context", None)
        self.logger.info(
            "已连接网关：app_id=%s，当前群=%s，pin=%s，微信在线=%s",
            self.config.app_id, self.current_chat() or "未知",
            pin.app_id if pin else None,
            getattr(context, "online", None))

    def on_chat_changed(self, info: ChatInfo) -> None:
        self._last_chat = normalize_title(info.chat_title)
        self.logger.info("切换群聊：%s", self._last_chat or "未知")

    def on_send_result(self, result) -> None:
        if getattr(result, "final", False) and not getattr(result, "ok", True):
            self.logger.warning("发送失败：%s %s %s", result.dispatch_id,
                                result.status, result.error)

    async def on_offer(self, offer: Offer) -> Decision:
        started = time.monotonic()
        dispatch = offer.dispatch_id or offer.offer_id
        if dispatch:
            if dispatch in self._seen:
                self.logger.info("dispatch=%s 重复投递，忽略 idempotent=true",
                                 dispatch)
                return Decision.rewrite()
            self._seen[dispatch] = None
            if len(self._seen) > 1000:
                self._seen.pop(next(iter(self._seen)))

        command = parse_command(offer.content)
        chat = self.current_chat() or normalize_title(
            offer.message.get("chat_title"))
        if chat:
            self._last_chat = chat
        name = normalize_name(offer.sender)

        if not command.kind:
            return Decision.rewrite()
        if not chat:
            return replies.consume(
                offer, ["无法识别当前群聊，请先在微信打开目标群。"])
        if not name:
            return replies.consume(offer, ["无法识别发送者昵称，请稍后再试。"])
        if not self.limiter.allow(chat, name):
            return replies.consume(offer, ["操作太快了，请 1 秒后再试。"])

        self.market.ensure_chat(chat)
        token = _DB_TIME.set(0.0)
        try:
            decision = await self._dispatch(offer, chat, name, command)
        except DbUnavailable:
            self.logger.warning("数据库不可用：group=%s name=%s", chat, name)
            decision = replies.consume(
                offer, ["炒股服务暂不可用，请稍后再试。"])
        except DbError as exc:
            self.logger.info("数据库拒绝：%s %s", exc.error_code, exc.message)
            if exc.error_code == "IDEMPOTENCY_CONFLICT":
                message = "这笔操作已经处理过了，请勿重复发送。"
            else:
                message = f"操作失败：{exc.message}"
            decision = replies.consume(offer, [message])
        except Exception:
            self.logger.exception("处理炒股指令失败")
            decision = Decision.rewrite()
        finally:
            db_ms = _DB_TIME.get() * 1000.0
            _DB_TIME.reset(token)

        elapsed_ms = (time.monotonic() - started) * 1000.0
        self.logger.info(
            "dispatch=%s group=%s name=%s cmd=%s action=%s db_ms=%.0f "
            "elapsed_ms=%.0f idempotent=false",
            dispatch, chat, name, command.kind,
            getattr(decision, "action", "rewrite"), db_ms, elapsed_ms)
        return decision

    # ---------- routing ----------

    async def _dispatch(self, offer: Offer, chat: str, name: str,
                        command: Command) -> Decision:
        ts = now_iso()
        kind = command.kind
        if kind == "help":
            return replies.consume(offer, [HELP_TEXT])

        welcome = await self._open_account(chat, name, ts)
        if kind == "quote":
            decision = await self._quote(offer, chat, command.arg)
        elif kind in ("buy", "sell"):
            decision = await self._trade(offer, chat, name, command, ts)
        elif kind == "portfolio":
            decision = await self._portfolio(offer, chat, name)
        elif kind == "assets":
            decision = await self._assets(offer, chat, name)
        elif kind == "rank":
            decision = await self._rank(offer, chat, command.arg)
        elif kind == "register_company":
            decision = await self._register_company(
                offer, chat, name, command.arg, ts)
        elif kind == "companies":
            decision = await self._companies(offer, chat)
        elif kind == "my_company":
            decision = await self._my_company(offer, chat, name)
        elif kind == "company_detail":
            decision = await self._company_detail(offer, chat, command.arg)
        else:
            return Decision.rewrite()
        return self._with_welcome(decision, welcome)

    async def _open_account(self, chat: str, name: str, ts: str) -> str:
        """首次任意炒股指令自动开户；首次发放启动金币并返回提示。"""
        if (chat, name) in self._opened:
            return ""
        account = await self._call(self.db.ensure_account, chat, name, ts)
        welcome = ""
        if not account.get("welcome_granted", False):
            await self._call(
                self.db.adjust_coins, chat, name, self.config.welcome_coins,
                "stock_welcome", welcome_key(chat, name), ts)
            welcome = (
                f"首次使用已自动开户，赠送 {self.config.welcome_coins} "
                "金币启动资金。")
        self._opened.add((chat, name))
        return welcome

    @staticmethod
    def _with_welcome(decision: Decision, welcome: str) -> Decision:
        if not welcome or decision.action != "consume" \
                or not decision.response:
            return decision
        items = list(decision.response)
        for index, item in enumerate(items):
            if not item.id and item.text:
                items[index] = ResponseItem.new(
                    text=f"{welcome}\n{item.text}")
                break
        return Decision.consume(
            response=items, pin=decision.pin,
            hold_seconds=decision.hold_seconds)

    # ---------- helpers ----------

    async def _call(self, fn, *args):
        started = time.monotonic()
        try:
            return await asyncio.to_thread(fn, *args)
        finally:
            _DB_TIME.set(_DB_TIME.get() + (time.monotonic() - started))

    async def _account(self, chat: str, name: str) -> Optional[dict]:
        try:
            return await self._call(self.db.account, chat, name)
        except DbError as exc:
            if exc.error_code in ("UNKNOWN_CODE", "not_found") \
                    or exc.status == 404:
                return None
            raise

    @staticmethod
    def _need_account_reply(offer: Offer) -> Decision:
        return replies.consume(offer, [
            "账户初始化失败，请稍后再试。"])

    def _company_price_map(self, companies: list[dict]) -> dict[str, int]:
        return {c["code"]: int(c["price_cents"]) for c in companies}

    async def _load_companies(self, chat: str) -> list[dict]:
        data = await self._call(self.db.companies, chat, False)
        return data.get("companies") or []

    async def _resolve_target(self, chat: str, text: str
                              ) -> Optional[tuple[str, str, str, int, bool]]:
        """返回 (类型, 代码, 名称, 现价分, 是否可交易)。"""
        stock = self.universe.resolve(text)
        if stock is not None:
            price = self.market.price(chat, stock.code)
            return ("system", stock.code, stock.name, price,
                    stock.enabled and price > 0)
        companies = await self._load_companies(chat)
        key = str(text or "").strip().upper()
        for company in companies:
            if company["code"].upper() == key \
                    or company["name"].strip().upper() == key:
                return ("company", company["code"], company["name"],
                        int(company["price_cents"]),
                        company["status"] == "active")
        return None

    # ---------- quote ----------

    async def _quote(self, offer: Offer, chat: str, arg: str) -> Decision:
        if not arg:
            market = self.market.ensure_chat(chat)
            index = market.index
            change = (index - 1000.0) / 1000.0 * 100.0
            lines = [f"【本群指数】{index:.2f}（{change:+.2f}%）"]
            for stock in self.universe.stocks[:8]:
                price = market.prices.get(stock.code, stock.base_price_cents)
                pct = self.market.change_pct(chat, stock.code)
                lines.append(
                    f"{stock.code} {stock.name}：{fmt_coins(price)}"
                    f"（{pct:+.2f}%）")
            lines.append("发送「行情 代码」查看个股；"
                         "公司股票用「行情 C0001」。")
            return replies.consume(offer, lines)

        stock = self.universe.resolve(arg)
        if stock is not None:
            price = self.market.price(chat, stock.code)
            pct = self.market.change_pct(chat, stock.code)
            history = self.market.history_for(chat, stock.code)
            day_prices = [p for _, p in history]
            high = max(day_prices) if day_prices else price
            low = min(day_prices) if day_prices else price
            status = "正常交易" if stock.enabled else "已停用"
            lines = [
                f"【{stock.code} {stock.name}】{stock.industry}",
                f"现价：{fmt_coins(price)} 金币（{pct:+.2f}%）",
                f"日内：{fmt_coins(low)} ~ {fmt_coins(high)}"
                f"｜状态：{status}",
                f"参考价：{fmt_coins(stock.base_price_cents)}",
            ]
            return replies.consume(offer, lines)

        target = await self._resolve_target(chat, arg)
        if target is None:
            return replies.consume(offer, [f"找不到股票或公司：{arg}"])
        _, code, _, _, _ = target
        data = await self._call(self.db.company, chat, code)
        return replies.consume(offer, self._company_lines(data["company"]))

    # ---------- trading ----------

    async def _trade(self, offer: Offer, chat: str, name: str,
                     command: Command, ts: str) -> Decision:
        if command.qty <= 0:
            return replies.consume(offer, ["数量必须是正整数。"])
        target = await self._resolve_target(chat, command.arg)
        if target is None:
            return replies.consume(offer, [f"找不到股票或公司：{command.arg}"])
        kind, code, display, price, tradable = target
        if not tradable:
            return replies.consume(offer, [f"{code} {display} 当前不可交易。"])
        if price <= 0:
            return replies.consume(offer, [f"{code} 暂无有效报价。"])

        if command.kind == "buy":
            exec_price = (price * 1005 + 999) // 1000
        else:
            exec_price = max(1, price * 995 // 1000)
        amount = command.qty * exec_price
        if amount > self.config.max_trade_amount_coins * 100:
            return replies.consume(offer, [
                f"单笔成交额不能超过 "
                f"{self.config.max_trade_amount_coins} 金币（当前 "
                f"{fmt_coins(amount)} 金币）。"])

        account = await self._account(chat, name)
        if account is None:
            return self._need_account_reply(offer)
        if account.get("trades_today", 0) >= self.config.max_trades_per_day:
            return replies.consume(offer, [
                f"今日交易已达 {self.config.max_trades_per_day} 次上限，"
                "明天再来。"])
        if command.kind == "buy":
            if int(account["player"]["coin_cents"]) < amount:
                return replies.consume(offer, [
                    f"金币不足：需要 {fmt_coins(amount)} 金币，"
                    f"当前 {fmt_coins(account['player']['coin_cents'])}。"])

        dispatch = offer.dispatch_id or offer.offer_id
        key = trade_key(chat, dispatch)
        result = await self._call(
            self.db.trade, chat, name, code, command.kind, command.qty,
            exec_price, dispatch, key, ts)
        trade = result["trade"]
        player = result["player"]
        position = result.get("position")
        verb = "买入" if command.kind == "buy" else "卖出"
        lines = [
            f"{verb}成功：{code} {display} {trade['qty']} 股"
            f" @ {fmt_coins(trade['price_cents'])} 金币",
            f"成交额：{fmt_coins(trade['amount_cents'])} 金币",
            f"余额：{fmt_coins(player['coin_cents'])} 金币",
        ]
        if position:
            lines.append(
                f"持仓：{position['qty']} 股｜成本 "
                f"{fmt_coins(position['cost_cents'])} 金币")
        else:
            lines.append("持仓：已清空")
        if kind == "company":
            lines.append("公司股票会从流通股中成交。")
        return replies.consume(offer, lines)

    # ---------- portfolio / assets ----------

    async def _position_values(self, chat: str,
                               positions: list[dict]) -> list[dict]:
        companies = await self._load_companies(chat)
        company_prices = self._company_price_map(companies)
        market_prices = self.market.snapshot(chat)
        rows = []
        for position in positions:
            code = position["code"]
            price = company_prices.get(code) if code.startswith("C") \
                else market_prices.get(code)
            if price is None:
                price = 0
            qty = int(position["qty"])
            cost = int(position["cost_cents"])
            value = qty * int(price)
            rows.append({**position, "price_cents": int(price),
                         "value_cents": value, "pnl_cents": value - cost})
        return rows

    async def _portfolio(self, offer: Offer, chat: str, name: str) -> Decision:
        account = await self._account(chat, name)
        if account is None:
            return self._need_account_reply(offer)
        rows = await self._position_values(chat, account["positions"])
        companies = await self._load_companies(chat)
        owned = [c for c in companies
                 if c["owner"] == name and c["status"] == "active"]
        if not rows and not owned:
            return replies.consume(offer, [
                f"【持仓】{name}：暂无持仓。"
                f"金币 {fmt_coins(account['player']['coin_cents'])}。"])
        total_cost = sum(r["cost_cents"] for r in rows)
        total_value = sum(r["value_cents"] for r in rows)
        lines = [f"【持仓】{name}"]
        for row in rows[:15]:
            pct = (row["pnl_cents"] / row["cost_cents"] * 100.0
                   if row["cost_cents"] else 0.0)
            lines.append(
                f"{row['code']}：{row['qty']} 股｜现价 "
                f"{fmt_coins(row['price_cents'])}｜浮盈 "
                f"{fmt_coins(row['pnl_cents'])}（{pct:+.2f}%）")
        for company in owned:
            lines.append(
                f"{company['code']} {company['name']}：老板持股 "
                f"{company['owner_shares']} 股｜市值 "
                f"{fmt_coins(company['owner_shares'] * company['price_cents'])}")
        lines.append(
            f"成本 {fmt_coins(total_cost)}｜市值 "
            f"{fmt_coins(total_value)}｜浮盈 "
            f"{fmt_coins(total_value - total_cost)}")
        return replies.consume(offer, lines)

    async def _assets(self, offer: Offer, chat: str, name: str) -> Decision:
        account = await self._account(chat, name)
        if account is None:
            return self._need_account_reply(offer)
        rows = await self._position_values(chat, account["positions"])
        companies = await self._load_companies(chat)
        owned = [c for c in companies
                 if c["owner"] == name and c["status"] == "active"]
        market_value = sum(r["value_cents"] for r in rows)
        owner_value = sum(
            c["owner_shares"] * c["price_cents"] for c in owned)
        coins = int(account["player"]["coin_cents"])
        total = coins + market_value + owner_value
        lines = [
            f"【资产】{name}",
            f"金币：{fmt_coins(coins)}（本群第 "
            f"{account.get('coin_rank', 0)} 名）",
            f"持仓市值：{fmt_coins(market_value)}",
        ]
        if owned:
            lines.append(
                f"公司持股：{fmt_coins(owner_value)}（{len(owned)} 家）")
        lines += [
            f"总资产：{fmt_coins(total)} 金币",
            f"今日交易：{account.get('trades_today', 0)} / "
            f"{self.config.max_trades_per_day} 次",
        ]
        return replies.consume(offer, lines)

    # ---------- ranks ----------

    async def _rank(self, offer: Offer, chat: str, arg: str) -> Decision:
        try:
            limit = int(arg) if arg else 10
        except ValueError:
            limit = 10
        limit = max(1, min(50, limit))
        data = await self._call(self.db.accounts, chat)
        accounts = data.get("accounts") or []
        companies = await self._load_companies(chat)
        company_prices = self._company_price_map(companies)
        owner_values: dict[str, int] = {}
        for company in companies:
            if company["status"] != "active":
                continue
            owner_values[company["owner"]] = owner_values.get(
                company["owner"], 0) + (
                int(company["owner_shares"]) * int(company["price_cents"]))
        market_prices = self.market.snapshot(chat)
        rows = []
        for row in accounts:
            value = int(row.get("coin_cents") or 0)
            for position in row.get("positions") or []:
                code = position["code"]
                price = company_prices.get(code) if code.startswith("C") \
                    else market_prices.get(code)
                if price:
                    value += int(position["qty"]) * int(price)
            value += owner_values.get(row["name"], 0)
            rows.append({"name": row["name"], "total_cents": value})
        rows.sort(key=lambda r: (-r["total_cents"], r["name"]))
        if not rows:
            return replies.consume(offer, ["本群还没有炒股账户。"])
        await self._call(self.db.snapshot_ranks, chat, rows[:200], now_iso())
        ranked = await self._call(self.db.ranks, chat, limit)
        entries = ranked.get("entries") or []
        if not entries:
            entries = [{"rank": index, "name": row["name"],
                        "total_cents": row["total_cents"]}
                       for index, row in enumerate(rows[:limit], 1)]
        lines = [f"【股票总资产排行】前 {len(entries)} 名"]
        for entry in entries:
            lines.append(
                f"{entry['rank']}. {entry['name']}："
                f"{fmt_coins(entry['total_cents'])} 金币")
        return replies.consume(offer, lines)

    # ---------- companies ----------

    async def _register_company(self, offer: Offer, chat: str, name: str,
                                company_name: str, ts: str) -> Decision:
        company_name = company_name.strip()
        if not company_name:
            return replies.consume(offer, ["公司名称不能为空，最多 16 个字符。"])
        account = await self._account(chat, name)
        if account is None:
            return self._need_account_reply(offer)
        fee_cents = self.config.company_register_fee_coins * 100
        if int(account["player"]["coin_cents"]) < fee_cents:
            return replies.consume(offer, [
                f"注册公司需要 {self.config.company_register_fee_coins} 金币，"
                f"当前只有 {fmt_coins(account['player']['coin_cents'])}。"])
        result = await self._call(
            self.db.register_company, chat, name, company_name,
            register_key(chat, name), ts)
        company = result["company"]
        return replies.consume(offer, [
            f"注册成功：{company['code']} {company['name']}",
            f"老板：{name}｜持股 {company['owner_shares']} 股｜"
            f"流通 {company['float_shares']} 股",
            f"公司现金：{fmt_coins(company['cash_cents'])} 金币｜"
            f"股价：{fmt_coins(company['price_cents'])} 金币",
            "股票代码已进入本群股票池，可买卖；每天结算经营盈亏。"])

    async def _companies(self, offer: Offer, chat: str) -> Decision:
        companies = await self._load_companies(chat)
        if not companies:
            return replies.consume(offer, [
                "本群还没有虚拟公司。发送「注册公司 名称」花 "
                f"{self.config.company_register_fee_coins} 金币开一家。"])
        lines = ["【本群公司】"]
        for company in companies[:20]:
            status = "经营中" if company["status"] == "active" else "已退市"
            lines.append(
                f"{company['code']} {company['name']}｜老板 "
                f"{company['owner']}｜股价 "
                f"{fmt_coins(company['price_cents'])}｜市值 "
                f"{fmt_coins(company['market_cap_cents'])}｜{status}")
        return replies.consume(offer, lines)

    async def _my_company(self, offer: Offer, chat: str,
                          name: str) -> Decision:
        companies = await self._load_companies(chat)
        mine = [c for c in companies
                if c["owner"] == name and c["status"] == "active"]
        if not mine:
            return replies.consume(offer, [
                "你还没有在经营公司。发送「注册公司 名称」开一家。"])
        return replies.consume(offer, self._company_lines(mine[0]))

    async def _company_detail(self, offer: Offer, chat: str,
                              arg: str) -> Decision:
        if not arg:
            return replies.consume(offer, ["用法：公司详情 C0001"])
        companies = await self._load_companies(chat)
        key = arg.strip().upper()
        match = [c for c in companies
                 if c["code"].upper() == key
                 or c["name"].strip().upper() == key]
        if not match:
            return replies.consume(offer, [f"找不到公司：{arg}"])
        return replies.consume(offer, self._company_lines(match[0]))

    @staticmethod
    def _company_lines(company: dict) -> list[str]:
        status = "经营中" if company["status"] == "active" else "已退市"
        lines = [
            f"【{company['code']} {company['name']}】{status}",
            f"老板：{company['owner']}｜股价 "
            f"{fmt_coins(company['price_cents'])} 金币｜市值 "
            f"{fmt_coins(company['market_cap_cents'])} 金币",
            f"公司现金：{fmt_coins(company['cash_cents'])} 金币｜"
            f"总股本 {company['total_shares']}｜流通 "
            f"{company['float_shares']}",
        ]
        results = company.get("recent_results") or []
        if results:
            parts = [
                f"{row['date']} {fmt_coins(row['profit_cents'])}"
                for row in results]
            lines.append("近期经营：" + "；".join(parts))
        else:
            lines.append("近期经营：暂无结算记录")
        return lines

    # ---------- background ----------

    def run_tick(self) -> None:
        self.market.tick_all()

    async def settle_companies(self) -> None:
        date = today()
        ts = now_iso()
        for chat in list(self.market.markets):
            try:
                companies = await self._load_companies(chat)
            except (DbError, DbUnavailable):
                self.logger.warning("结算跳过：无法读取公司 group=%s", chat)
                continue
            for company in companies:
                if company["status"] != "active":
                    continue
                key = (chat, company["code"], date)
                if key in self._settled:
                    continue
                profit = company_rules.daily_profit_cents(
                    chat, company["code"], date)
                try:
                    await self._call(
                        self.db.settle_company, chat, company["code"], date,
                        profit, settle_key(chat, company["code"], date), ts)
                except (DbError, DbUnavailable) as exc:
                    self.logger.warning(
                        "结算失败：%s %s %s", chat, company["code"], exc)
                    continue
                self._settled.add(key)
                self.logger.info(
                    "公司结算：group=%s code=%s date=%s profit=%d",
                    chat, company["code"], date, profit)
