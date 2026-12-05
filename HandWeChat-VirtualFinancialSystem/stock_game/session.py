"""群内会话：指令路由、行情取价、数据库调用与回复。"""
from __future__ import annotations

import asyncio
import contextvars
import logging
import re
import time
from typing import Optional

from handwechat_gateway_sdk import (ChatInfo, Decision, Offer, PinInfo,
                                    ResponseItem)

from . import company as company_rules
from . import replies
from .chart import render_kline
from .commands import Command, parse_command
from .config import AppConfig
from .db_client import DbClient, DbError, DbUnavailable
from .idempotency import register_key, settle_key, trade_key, welcome_key
from .market import MarketEngine
from .rate_limit import RateLimiter
from .universe import Universe
from .util import (current_period, fmt_coins, normalize_name,
                   normalize_title, now_iso)

LOG = logging.getLogger("stock_game.session")
_DB_TIME = contextvars.ContextVar("stock_db_time", default=0.0)

HELP_TEXT = "\n".join([
    "【模拟炒股 · 指令】",
    "行情：看本群指数、系统股和公司股",
    "行情F001：看单只股票或公司",
    "买入F001-100：按市价买入 100 股",
    "卖出C001-5：按市价卖出 5 股；老板持股不足时自动从固定股扣",
    "清仓：一键卖出全部流通持仓",
    "持仓 / 资产：查看持仓与总资产",
    "注册公司云岭奶茶1000：开公司，资金 500~10000（默认 500）",
    "公司列表 / 我的公司 / 公司详情C001",
    "",
    "股票可用代码、名称或别名，例如「买入云岭-100」。",
    "首次发送任意炒股指令会自动开户，并赠送启动金币。",
    "规则：买卖各 0.02% 手续费；冲击按成交额比例，最高 0.15%。",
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
        self._settled_period = ""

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
        elif kind == "clear_positions":
            decision = await self._clear_positions(offer, chat, name, ts)
        elif kind == "assets":
            decision = await self._assets(offer, chat, name)
        elif kind == "register_company":
            decision = await self._register_company(
                offer, chat, name, command.arg, command.amount, ts)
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

    def _ticks_per_candle(self) -> int:
        return max(
            1, int(round(600.0 / max(0.1, self.config.tick_seconds))))

    def _max_candles(self) -> int:
        candle_seconds = max(
            1.0, self.config.tick_seconds * self._ticks_per_candle())
        return max(1, int(round(86400.0 / candle_seconds)))

    def _reply_with_chart(self, offer: Offer, lines: list[str],
                          points: list[tuple[int, float]], title: str,
                          subtitle: str, image_name: str,
                          value_kind: str) -> Decision:
        try:
            image = render_kline(
                points, title, subtitle, value_kind=value_kind,
                ticks_per_candle=self._ticks_per_candle(),
                max_candles=self._max_candles())
        except Exception:
            self.logger.exception("K 线图生成失败")
            image = None
        if image is None:
            return replies.consume(offer, lines)
        try:
            return replies.consume_with_image(
                offer, lines, image, image_name)
        except Exception:
            self.logger.exception("K 线图发送失败")
            return replies.consume(offer, lines)

    def _company_price_map(self, companies: list[dict]) -> dict[str, int]:
        return {c["code"]: int(c["price_cents"]) for c in companies}

    async def _load_companies(self, chat: str) -> list[dict]:
        data = await self._call(self.db.companies, chat, False)
        companies = data.get("companies") or []
        self.market.sync_companies(chat, companies)
        return companies

    def _market_company(self, chat: str, company: dict) -> dict:
        code = company["code"]
        price = self.market.price(chat, code)
        if price <= 0:
            return company
        merged = dict(company)
        merged["price_cents"] = price
        merged["market_cap_cents"] = price * int(company["total_shares"])
        day_open = self.market.ensure_chat(chat).day_open.get(code)
        if day_open:
            merged["day_open_price_cents"] = day_open
        return merged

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
                price = self.market.price(chat, company["code"])
                if price <= 0:
                    price = int(company["price_cents"])
                return ("company", company["code"], company["name"],
                        price, company["status"] == "active")
        return None

    # ---------- quote ----------

    async def _quote(self, offer: Offer, chat: str, arg: str) -> Decision:
        if not arg:
            market = self.market.ensure_chat(chat)
            if market.tick_no == 0:
                # 重启后第一次行情：先 tick 一次，避免整屏都是 0.00%。
                market = self.market.tick(chat)
            try:
                companies = await self._load_companies(chat)
            except DbError:
                companies = None
            index = market.index
            change = (index - 1000.0) / 1000.0 * 100.0
            index_1m = self.market.index_change_pct_1m(chat)
            lines = [f"【本群指数】{index:.2f}"
                     f"（{change:+.2f}%｜1分 {index_1m:+.2f}%）"]
            for stock in self.universe.stocks[:8]:
                price = market.prices.get(stock.code, stock.base_price_cents)
                pct = self.market.change_pct(chat, stock.code)
                pct_1m = self.market.change_pct_1m(chat, stock.code)
                lines.append(
                    f"{stock.code} {stock.name}：{fmt_coins(price)}"
                    f"（{pct:+.2f}%｜1分 {pct_1m:+.2f}%）")

            if companies is None:
                lines.append("公司行情暂不可用。")
            else:
                active = [c for c in companies
                          if c.get("status") == "active"]
                if active:
                    lines.append("")
                    lines.append("【本群公司】")
                    for company in active[:10]:
                        price = self.market.price(chat, company["code"])
                        if price <= 0:
                            price = int(company["price_cents"])
                        pct = self.market.change_pct(chat, company["code"])
                        pct_1m = self.market.change_pct_1m(
                            chat, company["code"])
                        lines.append(
                            f"{company['code']} {company['name']}："
                            f"{fmt_coins(price)} 金币"
                            f"（{pct:+.2f}%｜1分 {pct_1m:+.2f}%）")
                    if len(active) > 10:
                        lines.append(
                            f"…共 {len(active)} 家，发送「公司列表」查看全部。")

            lines.append("发送「行情F001」查看个股；"
                         "公司股票用「行情C001」。")
            lines.append("公司股票已计入本群指数。")
            return self._reply_with_chart(
                offer, lines, self.market.index_history_for(chat),
                "本群指数",
                f"指数 {index:.2f}（{change:+.2f}%）｜今日 K 线",
                "index.png", "index")

        stock = self.universe.resolve(arg)
        if stock is not None:
            price = self.market.price(chat, stock.code)
            pct = self.market.change_pct(chat, stock.code)
            pct_1m = self.market.change_pct_1m(chat, stock.code)
            history = self.market.history_for(chat, stock.code)
            day_prices = [p for _, p in history]
            high = max(day_prices) if day_prices else price
            low = min(day_prices) if day_prices else price
            status = "正常交易" if stock.enabled else "已停用"
            lines = [
                f"【{stock.code} {stock.name}】{stock.industry}",
                f"现价：{fmt_coins(price)} 金币"
                f"（{pct:+.2f}%｜1分 {pct_1m:+.2f}%）",
                f"日内：{fmt_coins(low)} ~ {fmt_coins(high)}"
                f"｜状态：{status}",
                f"参考价：{fmt_coins(stock.base_price_cents)}",
            ]
            return self._reply_with_chart(
                offer, lines, history,
                f"{stock.code} {stock.name}",
                f"现价 {fmt_coins(price)} 金币（{pct:+.2f}%）｜今日 K 线",
                f"{stock.code}.png", "price")

        target = await self._resolve_target(chat, arg)
        if target is None:
            return replies.consume(offer, [f"找不到股票或公司：{arg}"])
        _, code, _, _, _ = target
        data = await self._call(self.db.company, chat, code)
        company = self._market_company(chat, data["company"])
        company_price = int(company["price_cents"])
        company_pct = self.market.change_pct(chat, code)
        company_1m = self.market.change_pct_1m(chat, code)
        return self._reply_with_chart(
            offer, self._company_lines(company),
            self.market.history_for(chat, code),
            f"{code} {company['name']}",
            f"现价 {fmt_coins(company_price)} 金币"
            f"（{company_pct:+.2f}%｜1分 {company_1m:+.2f}%）｜今日 K 线",
            f"{code}.png", "price")

    async def _split_reference_qty(self, chat: str,
                                   raw: str) -> Optional[tuple[str, int]]:
        """把「代码/名称+数量」拆开，例如 F001-100 或 F00110 → F001 + 100/10。"""
        if not raw:
            return None
        companies = await self._load_companies(chat)
        references = set()
        for company in companies:
            references.add(company["code"].upper())
            references.add(company["name"].upper())
        for index in range(len(raw) - 1, 0, -1):
            reference, qty_text = raw[:index], raw[index:]
            if not qty_text.isdigit():
                continue
            qty = int(qty_text)
            if qty <= 0:
                continue
            if self.universe.resolve(reference) is not None \
                    or reference.upper() in references:
                return reference, qty
        return None

    # ---------- trading ----------

    async def _trade(self, offer: Offer, chat: str, name: str,
                     command: Command, ts: str) -> Decision:
        reference = command.arg
        qty = command.qty
        if qty <= 0:
            split = await self._split_reference_qty(chat, reference)
            if split is None:
                return replies.consume(offer, [
                    "格式：买入/卖出 代码-数量，"
                    "例如「买入F001-100」。"])
            reference, qty = split
        target = await self._resolve_target(chat, reference)
        if target is None:
            return replies.consume(offer, [f"找不到股票或公司：{reference}"])
        kind, code, display, price, tradable = target
        if not tradable:
            return replies.consume(offer, [f"{code} {display} 当前不可交易。"])
        if price <= 0:
            return replies.consume(offer, [f"{code} 暂无有效报价。"])

        if command.kind == "buy":
            exec_price = (price * 10002 + 9999) // 10000
        else:
            exec_price = max(1, price * 9998 // 10000)
        amount = qty * exec_price
        if amount > self.config.max_trade_amount_coins * 100 \
                and not (command.kind == "sell" and kind == "company"):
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
        max_amount = self.config.max_trade_amount_coins * 100
        impact = max(1, (exec_price * 15 * amount
                         + 5000 * max_amount) // (10000 * max_amount))
        owner_impact = max(1, (exec_price * qty * 2 + 30000) // 60000)
        result = await self._call(
            self.db.trade, chat, name, code, command.kind, qty,
            exec_price, dispatch, key, ts, impact, owner_impact)
        trade = result["trade"]
        owner_qty = int(trade.get("owner_qty") or 0)
        used_impact = owner_impact if owner_qty > 0 else impact
        if command.kind == "buy":
            new_company_price = int(trade["price_cents"]) + impact
        else:
            new_company_price = max(
                1, int(trade["price_cents"]) - used_impact)
        self.market.apply_trade_price(chat, code, new_company_price)
        player = result["player"]
        position = result.get("position")
        verb = "买入" if command.kind == "buy" else "卖出"
        lines = [
            f"{verb}成功：{code} {display} {trade['qty']} 股"
            f" @ {fmt_coins(trade['price_cents'])} 金币",
            f"成交额：{fmt_coins(trade['amount_cents'])} 金币",
            f"余额：{fmt_coins(player['coin_cents'])} 金币",
        ]
        if owner_qty > 0:
            float_qty = int(trade.get("float_qty") or 0)
            company = trade.get("company") or {}
            lines.insert(
                1, f"其中：流通股 {float_qty} 股、老板股 {owner_qty} 股")
            lines.append(
                f"老板持股：{company.get('owner_shares')} 股｜"
                f"流通股：{company.get('float_shares')} 股")
            if int(company.get("owner_shares") or 0) == 0:
                lines.append("老板股已全部转为流通股。")
        current_price = self.market.price(chat, code) \
            or int(trade["price_cents"])
        if position:
            float_pnl = int(position["qty"]) * current_price \
                - int(position["cost_cents"])
            lines.append(
                f"持仓：{position['qty']} 股｜成本 "
                f"{fmt_coins(position['cost_cents'])} 金币")
            lines.append(
                f"当前价：{fmt_coins(current_price)} 金币｜浮动盈亏："
                f"{fmt_coins(float_pnl)} 金币")
        else:
            lines.append("持仓：已清空")
            lines.append(f"当前价：{fmt_coins(current_price)} 金币")
        if kind == "company" and owner_qty == 0:
            lines.append("公司股票从流通股中成交。")
        return replies.consume(offer, lines)

    async def _clear_positions(self, offer: Offer, chat: str, name: str,
                               ts: str) -> Decision:
        account = await self._account(chat, name)
        if account is None:
            return self._need_account_reply(offer)
        positions = account.get("positions") or []
        if not positions:
            return replies.consume(offer, ["当前没有持仓。"])
        remaining = self.config.max_trades_per_day \
            - int(account.get("trades_today", 0))
        if remaining <= 0:
            return replies.consume(offer, [
                f"今日交易已达 {self.config.max_trades_per_day} 次上限，"
                "明天再来。"])
        targets = positions[:remaining]
        dispatch = offer.dispatch_id or offer.offer_id
        max_amount = self.config.max_trade_amount_coins * 100
        lines = ["【清仓】"]
        total_cents = 0
        sold = 0
        last_player = None
        for position in targets:
            code = position["code"]
            qty = int(position["qty"])
            target = await self._resolve_target(chat, code)
            if target is None:
                lines.append(f"{code}：找不到报价，跳过")
                continue
            _, code, display, price, tradable = target
            if not tradable or price <= 0:
                lines.append(f"{code}：当前不可交易，跳过")
                continue
            exec_price = max(1, price * 9998 // 10000)
            amount = qty * exec_price
            impact = max(1, (exec_price * 15 * amount
                             + 5000 * max_amount) // (10000 * max_amount))
            key = trade_key(chat, f"{dispatch}:clear:{code}")
            try:
                result = await self._call(
                    self.db.trade, chat, name, code, "sell", qty,
                    exec_price, f"{dispatch}:clear:{code}", key, ts, impact)
            except (DbError, DbUnavailable) as exc:
                lines.append(f"{code}：卖出失败（{exc.message}）")
                continue
            self.market.apply_trade_price(
                chat, code, max(1, exec_price - impact))
            total_cents += int(result["trade"]["amount_cents"])
            last_player = result["player"]
            sold += 1
            lines.append(
                f"{display} {qty} 股 @ {fmt_coins(exec_price)} 金币")
        lines.append(
            f"卖出 {sold} 只，到账 {fmt_coins(total_cents)} 金币")
        if len(positions) > len(targets):
            lines.append(
                f"今日交易次数不足，剩余 {len(positions) - len(targets)} "
                "只未卖出。")
        if last_player is not None:
            lines.append(
                f"余额：{fmt_coins(last_player['coin_cents'])} 金币")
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
            if code.startswith("C"):
                price = self.market.price(chat, code) \
                    or company_prices.get(code)
            else:
                price = market_prices.get(code)
            if price is None:
                price = 0
            qty = int(position["qty"])
            cost = int(position["cost_cents"])
            value = qty * int(price)
            day_open = self.market.day_open_price(chat, code)
            today_value = qty * day_open if day_open else cost
            rows.append({**position, "price_cents": int(price),
                         "value_cents": value, "pnl_cents": value - cost,
                         "day_open_cents": day_open,
                         "today_pnl_cents": value - today_value
                         if day_open else 0})
        return rows

    def _owned_today_pnl(self, chat: str, owned: list[dict]) -> int:
        total = 0
        for company in owned:
            price = self.market.price(chat, company["code"])
            if price <= 0:
                price = int(company["price_cents"])
            day_open = self.market.day_open_price(chat, company["code"])
            if day_open > 0:
                total += int(company["owner_shares"]) * (price - day_open)
        return total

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
        today_pnl = sum(r["today_pnl_cents"] for r in rows) \
            + self._owned_today_pnl(chat, owned)
        total_pnl = total_value - total_cost
        lines = [f"【持仓】{name}"]
        for row in rows[:15]:
            pct = (row["pnl_cents"] / row["cost_cents"] * 100.0
                   if row["cost_cents"] else 0.0)
            lines.append(
                f"{row['code']}：{row['qty']} 股｜现价 "
                f"{fmt_coins(row['price_cents'])}｜浮盈 "
                f"{fmt_coins(row['pnl_cents'])}（{pct:+.2f}%）")
        for company in owned:
            price = self.market.price(chat, company["code"])
            if price <= 0:
                price = int(company["price_cents"])
            lines.append(
                f"{company['code']} {company['name']}：老板持股 "
                f"{company['owner_shares']} 股｜市值 "
                f"{fmt_coins(company['owner_shares'] * price)}")
        lines.append(
            f"成本 {fmt_coins(total_cost)}｜市值 "
            f"{fmt_coins(total_value)}｜浮盈 "
            f"{fmt_coins(total_pnl)}")
        lines.append(
            f"今日盈亏：{fmt_coins(today_pnl)} 金币"
            f"｜持仓总盈亏：{fmt_coins(total_pnl)} 金币")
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
        owner_value = 0
        for company in owned:
            price = self.market.price(chat, company["code"])
            if price <= 0:
                price = int(company["price_cents"])
            owner_value += int(company["owner_shares"]) * price
        today_pnl = sum(r["today_pnl_cents"] for r in rows) \
            + self._owned_today_pnl(chat, owned)
        total_pnl = sum(r["pnl_cents"] for r in rows)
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
            f"今日盈亏：{fmt_coins(today_pnl)} 金币"
            f"｜持仓总盈亏：{fmt_coins(total_pnl)} 金币",
            f"今日交易：{account.get('trades_today', 0)} / "
            f"{self.config.max_trades_per_day} 次",
        ]
        return replies.consume(offer, lines)

    # ---------- companies ----------

    @staticmethod
    def _split_company_capital(raw: str,
                               ) -> tuple[str, int]:
        """从「名称+资金」中拆出资金，只接受 500~10000 且为 100 的倍数。"""
        match = re.match(r"^(.*?)(\d{3,5})$", raw)
        if match:
            base, digits = match.group(1), match.group(2)
            amount = int(digits)
            if base and 500 <= amount <= 10000 and amount % 100 == 0:
                return base, amount
        return raw, 0

    async def _register_company(self, offer: Offer, chat: str, name: str,
                                company_name: str, capital: int,
                                ts: str) -> Decision:
        company_name = company_name.strip()
        capital = int(capital or 0)
        if capital <= 0:
            company_name, capital = self._split_company_capital(company_name)
        if not company_name:
            return replies.consume(offer, ["公司名称不能为空，最多 16 个字符。"])
        if len(company_name) > 16:
            return replies.consume(offer, ["公司名称最多 16 个字符。"])
        min_capital = self.config.company_min_capital_coins
        max_capital = self.config.company_max_capital_coins
        capital = capital or min_capital
        if not min_capital <= capital <= max_capital:
            return replies.consume(offer, [
                f"注册资金需在 {min_capital}~{max_capital} 金币之间。"])
        account = await self._account(chat, name)
        if account is None:
            return self._need_account_reply(offer)
        if int(account["player"]["coin_cents"]) < capital * 100:
            return replies.consume(offer, [
                f"注册公司需要 {capital} 金币，"
                f"当前只有 {fmt_coins(account['player']['coin_cents'])}。"])
        result = await self._call(
            self.db.register_company, chat, name, company_name, capital,
            register_key(chat, name), ts)
        company = result["company"]
        await self._load_companies(chat)
        burn = self.config.company_register_burn_coins
        return replies.consume(offer, [
            f"注册成功：{company['code']} {company['name']}",
            f"注册资金：{capital} 金币｜公司现金："
            f"{fmt_coins(company['cash_cents'])}｜耗损：{burn} 金币",
            f"老板：{name}｜持股 {company['owner_shares']} 股｜"
            f"流通 {company['float_shares']} 股",
            f"股价：{fmt_coins(company['price_cents'])} 金币",
            "股票代码已进入本群股票池，可买卖；每小时结算经营盈亏。"])

    async def _companies(self, offer: Offer, chat: str) -> Decision:
        companies = await self._load_companies(chat)
        if not companies:
            return replies.consume(offer, [
                "本群还没有虚拟公司。发送「注册公司云岭奶茶1000」花 "
                f"{self.config.company_min_capital_coins}~"
                f"{self.config.company_max_capital_coins} 金币开一家。"])
        lines = ["【本群公司】"]
        for company in companies[:20]:
            company = self._market_company(chat, company)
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
                "你还没有在经营公司。发送「注册公司云岭奶茶1000」开一家。"])
        return replies.consume(
            offer, self._company_lines(self._market_company(chat, mine[0])))

    async def _company_detail(self, offer: Offer, chat: str,
                              arg: str) -> Decision:
        if not arg:
            return replies.consume(offer, ["用法：公司详情C001"])
        companies = await self._load_companies(chat)
        key = arg.strip().upper()
        match = [c for c in companies
                 if c["code"].upper() == key
                 or c["name"].strip().upper() == key]
        if not match:
            return replies.consume(offer, [f"找不到公司：{arg}"])
        return replies.consume(
            offer, self._company_lines(self._market_company(chat, match[0])))

    @staticmethod
    def _company_lines(company: dict) -> list[str]:
        status = "经营中" if company["status"] == "active" else "已退市"
        lines = [
            f"【{company['code']} {company['name']}】{status}",
            f"老板：{company['owner']}｜股价 "
            f"{fmt_coins(company['price_cents'])} 金币｜市值 "
            f"{fmt_coins(company['market_cap_cents'])} 金币",
        ]
        day_open = int(company.get("day_open_price_cents") or 0)
        if day_open > 0:
            pct = (int(company["price_cents"]) - day_open) / day_open * 100.0
            lines.append(
                f"日涨跌：{pct:+.2f}%｜开盘 {fmt_coins(day_open)} 金币")
        lines += [
            f"注册资本：{fmt_coins(company.get('capital_cents') or 0)} 金币｜"
            f"公司现金：{fmt_coins(company['cash_cents'])} 金币",
            f"总股本 {company['total_shares']}｜流通 "
            f"{company['float_shares']}",
        ]
        results = company.get("recent_results") or []
        if results:
            parts = [
                f"{row['period']} {fmt_coins(row['profit_cents'])}"
                for row in results]
            lines.append("近期经营：" + "；".join(parts))
        else:
            lines.append("近期经营：暂无结算记录")
        return lines

    # ---------- background ----------

    def run_tick(self) -> None:
        self.market.tick_all()

    async def sync_company_prices(self) -> None:
        ts = now_iso()
        for chat in list(self.market.markets):
            try:
                companies = await self._load_companies(chat)
            except (DbError, DbUnavailable):
                continue
            rows = []
            for company in companies:
                if company.get("status") != "active":
                    continue
                price = self.market.price(chat, company["code"])
                if price > 0 \
                        and price != int(company.get("price_cents") or 0):
                    rows.append({"code": company["code"],
                                 "price_cents": price})
            if not rows:
                continue
            try:
                await self._call(
                    self.db.sync_company_prices, chat, rows, ts)
            except (DbError, DbUnavailable) as exc:
                self.logger.warning(
                    "公司价格同步失败：%s %s", chat, exc)

    async def settle_companies(self) -> None:
        period = current_period()
        if self._settled_period != period:
            self._settled.clear()
            self._settled_period = period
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
                key = (chat, company["code"], period)
                if key in self._settled:
                    continue
                capital_cents = int(company.get("capital_cents") or 50000)
                profit = company_rules.hourly_profit_cents(
                    chat, company["code"], period, capital_cents,
                    self.config.company_hourly_profit_percent)
                try:
                    result = await self._call(
                        self.db.settle_company, chat, company["code"], period,
                        profit, settle_key(chat, company["code"], period), ts)
                    settled = (result or {}).get("company") or {}
                    price = int(settled.get("price_cents") or 0)
                    if settled.get("status") == "active" and price > 0:
                        self.market.set_company_anchor(
                            chat, company["code"], price,
                            name=settled.get("name"))
                except (DbError, DbUnavailable) as exc:
                    self.logger.warning(
                        "结算失败：%s %s %s", chat, company["code"], exc)
                    continue
                self._settled.add(key)
                self.logger.info(
                    "公司结算：group=%s code=%s period=%s profit=%d",
                    chat, company["code"], period, profit)
            try:
                await self._load_companies(chat)
            except (DbError, DbUnavailable):
                pass
