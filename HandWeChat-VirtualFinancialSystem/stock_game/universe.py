"""系统股票池：加载、校验与代码/名称/别名解析。"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


class UniverseError(Exception):
    pass


@dataclass(frozen=True)
class Stock:
    code: str
    name: str
    industry: str
    base_price_cents: int
    volatility: float
    beta: float
    gamma: float
    shares: int
    aliases: tuple[str, ...] = ()
    enabled: bool = True
    in_index: bool = True

    @property
    def is_company(self) -> bool:
        return self.code.startswith("C")


class Universe:
    def __init__(self, stocks: list[Stock], industries: list[str]):
        self.stocks = [s for s in stocks if s.enabled]
        self.all_stocks = list(stocks)
        self.industries = tuple(industries)
        self._by_code = {s.code.upper(): s for s in stocks}
        self._by_name: dict[str, Stock] = {}
        for stock in stocks:
            for alias in (stock.name, *stock.aliases):
                key = alias.strip().upper()
                if key:
                    self._by_name.setdefault(key, stock)

    @classmethod
    def load(cls, path: str | Path) -> "Universe":
        p = Path(path)
        if not p.exists():
            raise UniverseError(f"universe file not found: {p}")
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise UniverseError(f"invalid JSON in {p}: {exc}") from exc
        stocks_raw = raw.get("stocks") if isinstance(raw, dict) else None
        if not isinstance(stocks_raw, list) or not stocks_raw:
            raise UniverseError("universe.stocks must be a non-empty list")
        industries = raw.get("industries") or []
        if not isinstance(industries, list):
            raise UniverseError("universe.industries must be a list")
        stocks: list[Stock] = []
        seen_codes: set[str] = set()
        seen_aliases: dict[str, str] = {}
        for index, item in enumerate(stocks_raw):
            if not isinstance(item, dict):
                raise UniverseError(f"stocks[{index}] must be an object")
            code = str(item.get("code") or "").strip().upper()
            name = str(item.get("name") or "").strip()
            industry = str(item.get("industry") or "").strip()
            if not code or not name:
                raise UniverseError(f"stocks[{index}] requires code and name")
            if code in seen_codes:
                raise UniverseError(f"duplicate stock code: {code}")
            if industries and industry not in industries:
                raise UniverseError(f"unknown industry for {code}: {industry}")
            aliases = item.get("aliases") or []
            if not isinstance(aliases, list):
                raise UniverseError(f"stocks[{index}].aliases must be a list")
            for alias in [name, *aliases]:
                key = str(alias).strip().upper()
                if not key:
                    continue
                owner = seen_aliases.get(key)
                if owner is not None and owner != code:
                    raise UniverseError(
                        f"alias {alias!r} conflicts: {owner} vs {code}")
                seen_aliases[key] = code
            seen_codes.add(code)
            stocks.append(Stock(
                code=code,
                name=name,
                industry=industry,
                base_price_cents=int(item.get("base_price_cents") or 0),
                volatility=float(item.get("volatility") or 0.0),
                beta=float(item.get("beta") or 1.0),
                gamma=float(item.get("gamma") or 1.0),
                shares=int(item.get("shares") or 0),
                aliases=tuple(str(a).strip() for a in aliases if str(a).strip()),
                enabled=bool(item.get("enabled", True)),
                in_index=bool(item.get("in_index", True)),
            ))
        for stock in stocks:
            if stock.base_price_cents <= 0:
                raise UniverseError(f"{stock.code} base_price_cents must be > 0")
            if stock.shares <= 0:
                raise UniverseError(f"{stock.code} shares must be > 0")
        return cls(stocks, industries)

    def get(self, code: str) -> Optional[Stock]:
        return self._by_code.get(str(code or "").strip().upper())

    def resolve(self, text: str) -> Optional[Stock]:
        key = str(text or "").strip().upper()
        if not key:
            return None
        return self._by_code.get(key) or self._by_name.get(key)

    def by_industry(self) -> dict[str, list[Stock]]:
        groups: dict[str, list[Stock]] = {}
        for stock in self.stocks:
            groups.setdefault(stock.industry, []).append(stock)
        return groups
