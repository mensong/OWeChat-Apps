"""纯内存行情引擎：可复现的 tick、指数与新闻冲击。

不读写数据库、不读系统时间以外的外部状态；同一 chat_key + 日期 + tick
必然得到同一结果。随机数使用 xorshift32 + 三次均匀分布近似正态，避免
每支股票每 tick 创建 Random / 计算 sha256，50 支 × 1000 tick 可控制在
200ms 内。
"""
from __future__ import annotations

import math
import zlib
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

from .universe import Universe

TICK_LIMIT = 0.003          # 单 tick 限幅 ±0.3%
DAY_LIMIT = 0.05            # 系统股日涨跌停 ±5%
MARKET_SIGMA = 0.00075      # 市场因子波动
INDUSTRY_SIGMA = 0.001      # 行业因子波动
MEAN_REVERSION = 0.02
INDEX_BASE = 1000.0
NEWS_PROBABILITY = 0.003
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
class ChatMarket:
    chat_key: str
    day: str
    tick_no: int = 0
    prices: dict[str, int] = field(default_factory=dict)
    day_open: dict[str, int] = field(default_factory=dict)
    shocks: dict[str, list[Shock]] = field(default_factory=dict)
    history: dict[str, deque] = field(default_factory=dict)
    index: float = INDEX_BASE
    index_base: float = 0.0
    index_total: float = 0.0
    index_history: deque = field(default_factory=lambda: deque(maxlen=500))


class MarketEngine:
    def __init__(self, universe: Universe, history_limit: int = 500):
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
            history={code: deque(maxlen=self.history_limit)
                     for code in prices},
        )
        for code, price in prices.items():
            market.history[code].append((0, price))
        self.markets[chat_key] = market
        return market

    def reset_chat(self, chat_key: str) -> None:
        self.markets.pop(chat_key, None)

    # ---------- prices ----------

    def snapshot(self, chat_key: str) -> dict[str, int]:
        return dict(self.ensure_chat(chat_key).prices)

    def price(self, chat_key: str, code: str) -> int:
        return int(self.ensure_chat(chat_key).prices.get(code.upper(), 0))

    def has_price(self, chat_key: str, code: str) -> bool:
        return code.upper() in self.ensure_chat(chat_key).prices

    def set_company_price(self, chat_key: str, code: str, price_cents: int,
                          now: Optional[datetime] = None) -> None:
        market = self.ensure_chat(chat_key, now)
        code = code.upper()
        market.prices[code] = max(1, int(price_cents))
        market.day_open.setdefault(code, max(1, int(price_cents)))
        history = market.history.setdefault(
            code, deque(maxlen=self.history_limit))
        history.append((market.tick_no, market.prices[code]))

    def change_pct(self, chat_key: str, code: str) -> float:
        market = self.ensure_chat(chat_key)
        price = market.prices.get(code.upper())
        open_price = market.day_open.get(code.upper())
        if not price or not open_price:
            return 0.0
        return (price - open_price) / open_price * 100.0

    def history_for(self, chat_key: str, code: str) -> list[tuple[int, int]]:
        market = self.ensure_chat(chat_key)
        return list(market.history.get(code.upper(), ()))

    # ---------- ticks ----------

    def tick(self, chat_key: str,
             now: Optional[datetime] = None) -> ChatMarket:
        moment = now or datetime.now().astimezone()
        day = moment.date().isoformat()
        market = self.ensure_chat(chat_key, moment)
        if market.day != day:
            market.day = day
            market.tick_no = 0
            market.day_open = dict(market.prices)
        market.tick_no += 1
        tick = market.tick_no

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

            idle = (u1 + u2 + u3 - 1.5) * 2.0 * volatility
            if idle > 0.0025:
                idle = 0.0025
            elif idle < -0.0025:
                idle = -0.0025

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
                magnitude = direction * (0.005 + extra[1] * 0.025)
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
            low = (open_price * 95 + 99) // 100
            high = (open_price * 105) // 100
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
            history[code].append((tick, new_price))

        market.index_total = total
        market.index = INDEX_BASE * total / market.index_base
        market.index_history.append((tick, market.index))
        return market

    def tick_all(self, now: Optional[datetime] = None) -> None:
        for chat_key in list(self.markets):
            self.tick(chat_key, now)
