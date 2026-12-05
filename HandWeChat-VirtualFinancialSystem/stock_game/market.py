"""纯内存行情引擎：可复现的 tick、指数与新闻冲击。

不读写数据库、不读系统时间以外的外部状态；同一 chat_key + 日期 + tick
必然得到同一结果。随机数使用 xorshift32 + 三次均匀分布近似正态，避免
每支股票每 tick 创建 Random / 计算 sha256，50 支 × 1000 tick 可控制在
200ms 内。
"""
from __future__ import annotations

import json
import math
import os
import zlib
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Optional

from .universe import Universe

TICK_LIMIT = 0.012          # 系统股单 tick 限幅 ±1.2%
DAY_LIMIT = 0.15            # 系统股日涨跌停 ±15%
COMPANY_TICK_LIMIT = 0.01   # 公司股单 tick 限幅 ±1%
COMPANY_HOUR_LIMIT = 0.10   # 公司股小时限幅 ±10%
COMPANY_VOLATILITY = 0.004  # 公司股个股波动
COMPANY_MEAN_REVERSION = 0.02
MARKET_SIGMA = 0.0020       # 市场因子波动
INDUSTRY_SIGMA = 0.0025     # 行业因子波动
MEAN_REVERSION = 0.008
INDEX_BASE = 1000.0
NEWS_PROBABILITY = 0.005
VOLATILITY_SCALE = 2.5
HISTORY_LIMIT = 17280       # 24 小时 × 720 tick/小时（5 秒/tick）
_U32 = 0xFFFFFFFF
_INV_U32 = 1.0 / 4294967296.0
_ZERO_SEED = 0x9E3779B9


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _draw(state: int, count: int) -> tuple[list[float], int]:
    """从 xorshift32 状态连续取 count 个 [0,1) 均匀数。"""
    values = []
    for _ in range(count):
        state ^= (state << 13) & _U32
        state ^= state >> 17
        state ^= (state << 5) & _U32
        state &= _U32
        values.append(state * _INV_U32)
    return values, state


def _approx_gauss(u1: float, u2: float, u3: float) -> float:
    """三次均匀分布之和，标准差为 1。"""
    return (u1 + u2 + u3 - 1.5) * 2.0


def _seed32(text: str) -> int:
    return zlib.crc32(text.encode("utf-8")) or _ZERO_SEED


@dataclass
class Shock:
    magnitude: float
    half_life: int
    remaining: int

    @property
    def current(self) -> float:
        if self.remaining <= 0:
            return 0.0
        elapsed = self.half_life - self.remaining
        return self.magnitude * (0.5 ** (elapsed / max(1, self.half_life)))


@dataclass
class CompanySpec:
    code: str
    name: str
    anchor_cents: int
    shares: int = 1000


@dataclass
class ChatMarket:
    chat_key: str
    day: str
    tick_no: int = 0
    history_tick: int = 0
    prices: dict[str, int] = field(default_factory=dict)
    day_open: dict[str, int] = field(default_factory=dict)
    shocks: dict[str, list[Shock]] = field(default_factory=dict)
    history: dict[str, deque] = field(default_factory=dict)
    companies: dict[str, CompanySpec] = field(default_factory=dict)
    hour_key: str = ""
    hour_open: dict[str, int] = field(default_factory=dict)
    index: float = INDEX_BASE
    index_base: float = 0.0
    index_total: float = 0.0
    index_history: deque = field(
        default_factory=lambda: deque(maxlen=HISTORY_LIMIT))

    def to_state(self, history_points: Optional[int] = None) -> dict:
        if history_points is None:
            history_points = self.index_history.maxlen \
                or len(self.index_history)
        return {
            "day": self.day,
            "tick_no": self.tick_no,
            "history_tick": self.history_tick,
            "prices": {code: int(price) for code, price in self.prices.items()},
            "day_open": {code: int(price)
                         for code, price in self.day_open.items()},
            "index_total": float(self.index_total),
            "companies": {
                code: {"name": spec.name,
                       "anchor_cents": spec.anchor_cents,
                       "shares": spec.shares}
                for code, spec in self.companies.items()
            },
            "hour_key": self.hour_key,
            "hour_open": {code: int(price)
                          for code, price in self.hour_open.items()},
            "shocks": {
                code: [
                    {"magnitude": shock.magnitude,
                     "half_life": shock.half_life,
                     "remaining": shock.remaining}
                    for shock in shocks
                ]
                for code, shocks in self.shocks.items() if shocks
            },
            "history": {
                code: [[tick, price] for tick, price in list(points)[-history_points:]]
                for code, points in self.history.items() if points
            },
            "index_history": [[tick, index]
                              for tick, index in list(self.index_history)[-history_points:]],
        }


class MarketEngine:
    def __init__(self, universe: Universe,
                 history_limit: int = HISTORY_LIMIT):
        self.universe = universe
        self.history_limit = int(history_limit)
        self.markets: dict[str, ChatMarket] = {}
        self._code_seeds = {s.code: _seed32(f"stock|{s.code}")
                            for s in universe.stocks}
        self._industry_seeds = {name: _seed32(f"industry|{name}")
                                for name in universe.industries}
        # (code, base, volatility, beta, gamma, industry, seed, index_shares)
        self._live = [
            (s.code, max(1, s.base_price_cents), s.volatility, s.beta,
             s.gamma, s.industry, self._code_seeds[s.code],
             s.shares if s.in_index else 0)
            for s in universe.stocks
        ]

    # ---------- setup ----------

    def ensure_chat(self, chat_key: str,
                    now: Optional[datetime] = None) -> ChatMarket:
        market = self.markets.get(chat_key)
        if market is not None:
            return market
        day = (now or datetime.now().astimezone()).date().isoformat()
        prices = {s.code: s.base_price_cents for s in self.universe.stocks}
        index_base = sum(
            s.base_price_cents * s.shares
            for s in self.universe.stocks if s.in_index)
        market = ChatMarket(
            chat_key=chat_key,
            day=day,
            prices=prices,
            day_open=dict(prices),
            index_base=float(index_base) or 1.0,
            index_total=float(index_base),
            companies={},
            hour_key="",
            hour_open={},
            history={code: deque(maxlen=self.history_limit)
                     for code in prices},
            index_history=deque(maxlen=self.history_limit),
        )
        for code, price in prices.items():
            market.history[code].append((0, price))
        self.markets[chat_key] = market
        return market

    def reset_chat(self, chat_key: str) -> None:
        self.markets.pop(chat_key, None)

    # ---------- persistence ----------

    def snapshot_state(self) -> dict:
        return {
            "version": 1,
            "saved_at": datetime.now().astimezone().isoformat(
                timespec="seconds"),
            "markets": {chat: market.to_state()
                        for chat, market in self.markets.items()},
        }

    def save_state(self, path: str | Path) -> None:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_name(target.name + ".tmp")
        temp.write_text(
            json.dumps(self.snapshot_state(), ensure_ascii=False),
            encoding="utf-8")
        os.replace(temp, target)

    def load_state(self, path: str | Path) -> bool:
        target = Path(path)
        if not target.exists():
            return False
        raw = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("market state root must be an object")
        markets = raw.get("markets") or {}
        if not isinstance(markets, dict):
            raise ValueError("market state markets must be an object")
        restored = {}
        for chat_key, data in markets.items():
            if not isinstance(chat_key, str) or not isinstance(data, dict):
                continue
            restored[chat_key] = self._restore_market(chat_key, data)
        self.markets.update(restored)
        return bool(restored)

    def _restore_market(self, chat_key: str, data: dict) -> ChatMarket:
        base_prices = {s.code: s.base_price_cents for s in self.universe.stocks}
        prices = dict(base_prices)
        for code, value in (data.get("prices") or {}).items():
            try:
                price = int(value)
            except (TypeError, ValueError):
                continue
            if isinstance(code, str) and price > 0:
                prices[code] = price

        day = str(data.get("day") or
                  datetime.now().astimezone().date().isoformat())
        try:
            tick = max(0, int(data.get("tick_no") or 0))
        except (TypeError, ValueError):
            tick = 0
        try:
            history_tick = max(0, int(data.get("history_tick") or 0))
        except (TypeError, ValueError):
            history_tick = 0
        history_tick = max(history_tick, tick)

        day_open = dict(base_prices)
        for code, value in (data.get("day_open") or {}).items():
            try:
                price = int(value)
            except (TypeError, ValueError):
                continue
            if isinstance(code, str) and price > 0:
                day_open[code] = price
        for code, price in prices.items():
            day_open.setdefault(code, price)

        companies: dict[str, CompanySpec] = {}
        for code, spec_data in (data.get("companies") or {}).items():
            if not isinstance(code, str) or not isinstance(spec_data, dict):
                continue
            try:
                anchor = int(spec_data.get("anchor_cents") or 0)
                shares = int(spec_data.get("shares") or 1000)
            except (TypeError, ValueError):
                continue
            if anchor <= 0 or shares <= 0:
                continue
            companies[code] = CompanySpec(
                code=code,
                name=str(spec_data.get("name") or code),
                anchor_cents=anchor,
                shares=shares,
            )
            prices.setdefault(code, anchor)
            day_open.setdefault(code, anchor)

        hour_key = str(data.get("hour_key") or "")
        hour_open: dict[str, int] = {}
        for code, value in (data.get("hour_open") or {}).items():
            try:
                price = int(value)
            except (TypeError, ValueError):
                continue
            if isinstance(code, str) and price > 0:
                hour_open[code] = price

        history: dict[str, deque] = {}
        saved_history = data.get("history") or {}
        for code, price in prices.items():
            points = saved_history.get(code) \
                if isinstance(saved_history, dict) else None
            item = deque(maxlen=self.history_limit)
            if isinstance(points, list):
                for pair in points[-self.history_limit:]:
                    if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                        continue
                    try:
                        point_tick, point_price = int(pair[0]), int(pair[1])
                    except (TypeError, ValueError):
                        continue
                    if point_price > 0:
                        item.append((point_tick, point_price))
                        history_tick = max(history_tick, point_tick)
            if not item:
                item.append((history_tick, price))
            history[code] = item

        system_base = sum(
            s.base_price_cents * s.shares
            for s in self.universe.stocks if s.in_index)
        company_base = sum(100 * spec.shares for spec in companies.values())
        index_base = float(system_base + company_base) or 1.0
        index_total = float(sum(
            prices.get(s.code, s.base_price_cents) * s.shares
            for s in self.universe.stocks if s.in_index) + sum(
            prices.get(code, spec.anchor_cents) * spec.shares
            for code, spec in companies.items()))
        index = INDEX_BASE * index_total / index_base

        index_history: deque = deque(maxlen=self.history_limit)
        for pair in data.get("index_history") or []:
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                continue
            try:
                point_tick = int(pair[0])
                point_index = float(pair[1])
            except (TypeError, ValueError):
                continue
            index_history.append((point_tick, point_index))
            history_tick = max(history_tick, point_tick)
        if not index_history:
            index_history.append((history_tick, index))

        shocks: dict[str, list[Shock]] = {}
        for code, items in (data.get("shocks") or {}).items():
            if not isinstance(code, str) or not isinstance(items, list):
                continue
            parsed = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                try:
                    magnitude = float(item["magnitude"])
                    half_life = int(item["half_life"])
                    remaining = int(item["remaining"])
                except (KeyError, TypeError, ValueError):
                    continue
                if half_life > 0 and remaining > 0:
                    parsed.append(Shock(magnitude, half_life, remaining))
            if parsed:
                shocks[code] = parsed

        return ChatMarket(
            chat_key=chat_key,
            day=day,
            tick_no=tick,
            history_tick=history_tick,
            prices=prices,
            day_open=day_open,
            shocks=shocks,
            history=history,
            companies=companies,
            hour_key=hour_key,
            hour_open=hour_open,
            index=index,
            index_base=index_base,
            index_total=index_total,
            index_history=index_history,
        )

    # ---------- prices ----------

    def snapshot(self, chat_key: str) -> dict[str, int]:
        return dict(self.ensure_chat(chat_key).prices)

    def price(self, chat_key: str, code: str) -> int:
        return int(self.ensure_chat(chat_key).prices.get(code.upper(), 0))

    def has_price(self, chat_key: str, code: str) -> bool:
        return code.upper() in self.ensure_chat(chat_key).prices

    def sync_companies(self, chat_key: str,
                       companies: list[dict]) -> None:
        """把数据库里的公司同步到内存行情；新增公司从当前价开始。"""
        market = self.ensure_chat(chat_key)
        today = datetime.now().astimezone().date().isoformat()
        active = {
            str(company["code"]).upper(): company
            for company in companies
            if company.get("status") == "active"
        }

        for code in list(market.companies):
            if code in active:
                continue
            spec = market.companies.pop(code)
            market.index_base -= 100 * spec.shares
            price = market.prices.pop(code, spec.anchor_cents)
            market.index_total -= price * spec.shares
            market.day_open.pop(code, None)
            market.hour_open.pop(code, None)
            market.history.pop(code, None)

        for code, company in active.items():
            try:
                price = int(company.get("price_cents") or 0)
            except (TypeError, ValueError):
                continue
            if price <= 0:
                continue
            name = str(company.get("name") or code)
            day_open = int(company.get("day_open_price_cents") or 0)
            day_date = company.get("day_open_date")
            spec = market.companies.get(code)
            if spec is None:
                spec = CompanySpec(code, name, price, 1000)
                market.companies[code] = spec
                market.index_base += 100 * spec.shares
                if code not in market.prices:
                    market.prices[code] = price
                    market.index_total += price * spec.shares
                if day_open > 0 and day_date == today:
                    market.day_open[code] = day_open
                else:
                    market.day_open.setdefault(code, price)
                if code not in market.history:
                    market.history[code] = deque(maxlen=self.history_limit)
                    market.history[code].append(
                        (market.history_tick, market.prices[code]))
            else:
                spec.name = name
                if day_open > 0 and day_date == today:
                    market.day_open[code] = day_open
                market.prices.setdefault(code, price)

        market.index_base = max(1.0, market.index_base)
        market.index = INDEX_BASE * market.index_total / market.index_base

    def set_company_anchor(self, chat_key: str, code: str,
                           price_cents: int, name: Optional[str] = None) -> None:
        """小时结算后把公司价格重设为基本面锚点。"""
        market = self.ensure_chat(chat_key)
        code = code.upper()
        price = max(1, int(price_cents))
        spec = market.companies.get(code)
        if spec is None:
            spec = CompanySpec(code, name or code, price, 1000)
            market.companies[code] = spec
            market.index_base += 100 * spec.shares
            previous = market.prices.get(code, 0)
            if previous:
                market.index_total -= previous * spec.shares
            market.prices[code] = price
            market.index_total += price * spec.shares
            market.day_open.setdefault(code, price)
        else:
            previous = market.prices.get(code, spec.anchor_cents)
            market.index_total += (price - previous) * spec.shares
            spec.anchor_cents = price
            if name:
                spec.name = name
            market.prices[code] = price
        market.hour_open[code] = price
        market.history.setdefault(
            code, deque(maxlen=self.history_limit)).append(
            (market.history_tick, price))
        market.index_base = max(1.0, market.index_base)
        market.index = INDEX_BASE * market.index_total / market.index_base

    def set_company_price(self, chat_key: str, code: str, price_cents: int,
                          now: Optional[datetime] = None) -> None:
        market = self.ensure_chat(chat_key, now)
        code = code.upper()
        price = max(1, int(price_cents))
        spec = market.companies.get(code)
        if spec is None and code.startswith("C"):
            spec = CompanySpec(code, code, price, 1000)
            market.companies[code] = spec
            market.index_base += 100 * spec.shares
        previous = market.prices.get(code)
        market.prices[code] = price
        if spec is not None:
            if previous:
                market.index_total += (price - previous) * spec.shares
            else:
                market.index_total += price * spec.shares
            market.index_base = max(1.0, market.index_base)
            market.index = INDEX_BASE * market.index_total / market.index_base
        market.day_open.setdefault(code, price)
        history = market.history.setdefault(
            code, deque(maxlen=self.history_limit))
        history.append((market.history_tick, market.prices[code]))

    def change_pct(self, chat_key: str, code: str) -> float:
        market = self.ensure_chat(chat_key)
        price = market.prices.get(code.upper())
        open_price = market.day_open.get(code.upper())
        if not price or not open_price:
            return 0.0
        return (price - open_price) / open_price * 100.0

    def day_open_price(self, chat_key: str, code: str) -> int:
        return int(self.ensure_chat(chat_key).day_open.get(code.upper(), 0))

    def change_pct_1m(self, chat_key: str, code: str,
                      ticks: int = 12) -> float:
        market = self.ensure_chat(chat_key)
        history = market.history.get(code.upper())
        if not history:
            return 0.0
        current = float(history[-1][1])
        target = market.history_tick - max(1, int(ticks))
        base = None
        for point_tick, point_price in reversed(history):
            if point_tick <= target:
                base = float(point_price)
                break
        if base is None:
            base = float(history[0][1])
        if base <= 0:
            return 0.0
        return (current - base) / base * 100.0

    def index_change_pct_1m(self, chat_key: str, ticks: int = 12) -> float:
        market = self.ensure_chat(chat_key)
        history = list(market.index_history)
        if not history:
            return 0.0
        current = float(history[-1][1])
        target = market.history_tick - max(1, int(ticks))
        base = None
        for point_tick, point_index in reversed(history):
            if point_tick <= target:
                base = float(point_index)
                break
        if base is None:
            base = float(history[0][1])
        if base <= 0:
            return 0.0
        return (current - base) / base * 100.0

    def apply_trade_price(self, chat_key: str, code: str,
                          price_cents: int) -> None:
        market = self.ensure_chat(chat_key)
        code = code.upper()
        price = max(1, int(price_cents))
        previous = market.prices.get(code)
        market.prices[code] = price
        if previous is not None and previous != price:
            stock = self.universe.get(code)
            if stock is not None and stock.in_index:
                market.index_total += (price - previous) * stock.shares
            spec = market.companies.get(code)
            if spec is not None:
                market.index_total += (price - previous) * spec.shares
            market.index_base = max(1.0, market.index_base)
            market.index = INDEX_BASE * market.index_total / market.index_base
        market.day_open.setdefault(code, price)
        history = market.history.setdefault(
            code, deque(maxlen=self.history_limit))
        history.append((market.history_tick, price))

    def history_for(self, chat_key: str, code: str) -> list[tuple[int, int]]:
        market = self.ensure_chat(chat_key)
        return list(market.history.get(code.upper(), ()))

    def index_history_for(self, chat_key: str) -> list[tuple[int, float]]:
        market = self.ensure_chat(chat_key)
        return list(market.index_history)

    # ---------- ticks ----------

    def tick(self, chat_key: str,
             now: Optional[datetime] = None) -> ChatMarket:
        moment = now or datetime.now().astimezone()
        day = moment.date().isoformat()
        market = self.ensure_chat(chat_key, moment)
        if market.day != day:
            market.day = day
            market.tick_no = 0
            market.history_tick = 0
            market.day_open = dict(market.prices)
            for points in market.history.values():
                points.clear()
            market.index_history.clear()
            market.hour_key = ""
            market.hour_open = {}
        hour_key = moment.strftime("%Y-%m-%d-%H")
        if market.hour_key != hour_key:
            market.hour_key = hour_key
            market.hour_open = dict(market.prices)
        market.tick_no += 1
        market.history_tick += 1
        tick = market.tick_no
        history_tick = market.history_tick

        base_seed = _seed32(f"{chat_key}|{day}")
        tick_state = ((base_seed ^ ((tick * 0x9E3779B1) & _U32)) & _U32) \
            or _ZERO_SEED
        market_vals, _ = _draw(tick_state ^ 0x5BD1E995, 3)
        market_return = _clamp(
            _approx_gauss(*market_vals) * MARKET_SIGMA,
            -TICK_LIMIT, TICK_LIMIT)
        industry_factors = {}
        for industry in self.universe.industries:
            industry_state = ((tick_state ^ self._industry_seeds[industry])
                              & _U32) or _ZERO_SEED
            values, _ = _draw(industry_state, 3)
            industry_factors[industry] = _clamp(
                _approx_gauss(*values) * INDUSTRY_SIGMA,
                -INDUSTRY_SIGMA * 1.5, INDUSTRY_SIGMA * 1.5)

        prices = market.prices
        day_open = market.day_open
        history = market.history
        shocks_map = market.shocks
        industry_get = industry_factors.get
        total = market.index_total

        for code, base, volatility, beta, gamma, industry, code_seed, \
                index_shares in self._live:
            prev = prices[code]
            state = ((tick_state ^ code_seed) & _U32) or _ZERO_SEED

            state ^= (state << 13) & _U32
            state ^= state >> 17
            state ^= (state << 5) & _U32
            state &= _U32
            u1 = state * _INV_U32
            state ^= (state << 13) & _U32
            state ^= state >> 17
            state ^= (state << 5) & _U32
            state &= _U32
            u2 = state * _INV_U32
            state ^= (state << 13) & _U32
            state ^= state >> 17
            state ^= (state << 5) & _U32
            state &= _U32
            u3 = state * _INV_U32
            state ^= (state << 13) & _U32
            state ^= state >> 17
            state ^= (state << 5) & _U32
            state &= _U32
            u4 = state * _INV_U32

            idle = (u1 + u2 + u3 - 1.5) * 2.0 * volatility \
                * VOLATILITY_SCALE
            if idle > 0.008:
                idle = 0.008
            elif idle < -0.008:
                idle = -0.008

            shocks = shocks_map.get(code)
            news = 0.0
            if shocks:
                keep = []
                for shock in shocks:
                    shock.remaining -= 1
                    if shock.remaining > 0:
                        keep.append(shock)
                        news += shock.current
                shocks = keep
                shocks_map[code] = keep
            if u4 < NEWS_PROBABILITY:
                extra, state = _draw(state, 3)
                direction = 1.0 if extra[0] < 0.5 else -1.0
                magnitude = direction * (0.01 + extra[1] * 0.04)
                half_life = 30 + int(extra[2] * 91)
                if shocks is None:
                    shocks = shocks_map[code] = []
                shocks.append(Shock(magnitude, half_life, half_life))
                news += magnitude

            ret = (beta * market_return
                   + gamma * industry_get(industry, 0.0)
                   + idle - MEAN_REVERSION * math.log(prev / base)
                   + news)
            if ret > TICK_LIMIT:
                ret = TICK_LIMIT
            elif ret < -TICK_LIMIT:
                ret = -TICK_LIMIT
            new_price = int(round(prev * (1.0 + ret + ret * ret * 0.5)))
            if new_price < 1:
                new_price = 1
            open_price = day_open.get(code, prev)
            low = (open_price * 85 + 99) // 100
            high = (open_price * 115) // 100
            if low < 1:
                low = 1
            if high < 1:
                high = 1
            if new_price < low:
                new_price = low
            elif new_price > high:
                new_price = high
            if new_price != prev and index_shares:
                total += (new_price - prev) * index_shares
            prices[code] = new_price
            history[code].append((history_tick, new_price))

        hour_open_map = market.hour_open
        for spec in market.companies.values():
            code = spec.code
            prev = prices.get(code, spec.anchor_cents)
            state = ((tick_state ^ _seed32(f"company|{code}")) & _U32) \
                or _ZERO_SEED
            values, _ = _draw(state, 3)
            idle = _approx_gauss(*values) * COMPANY_VOLATILITY
            if idle > 0.006:
                idle = 0.006
            elif idle < -0.006:
                idle = -0.006
            reversion = -COMPANY_MEAN_REVERSION * math.log(
                prev / max(1, spec.anchor_cents))
            ret = market_return + idle + reversion
            if ret > COMPANY_TICK_LIMIT:
                ret = COMPANY_TICK_LIMIT
            elif ret < -COMPANY_TICK_LIMIT:
                ret = -COMPANY_TICK_LIMIT
            new_price = int(round(prev * (1.0 + ret + ret * ret * 0.5)))
            if new_price < 1:
                new_price = 1
            hour_open_price = hour_open_map.get(code, prev)
            hour_low = max(1, hour_open_price * 90 // 100)
            hour_high = max(1, hour_open_price * 110 // 100)
            new_price = max(hour_low, min(hour_high, new_price))
            open_price = day_open.get(code, prev)
            day_low = max(1, open_price * 80 // 100)
            day_high = max(1, open_price * 120 // 100)
            new_price = max(day_low, min(day_high, new_price))
            if new_price != prev:
                total += (new_price - prev) * spec.shares
            prices[code] = new_price
            history.setdefault(
                code, deque(maxlen=self.history_limit)).append(
                (history_tick, new_price))

        market.index_total = total
        market.index = INDEX_BASE * total / market.index_base
        market.index_history.append((history_tick, market.index))
        return market

    def tick_all(self, now: Optional[datetime] = None) -> None:
        for chat_key in list(self.markets):
            self.tick(chat_key, now)
