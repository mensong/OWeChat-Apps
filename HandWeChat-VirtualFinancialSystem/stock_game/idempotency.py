"""幂等键生成规则，固定不可随实现变化。"""
from __future__ import annotations


def welcome_key(group_key: str, name: str) -> str:
    return f"stock:welcome:{group_key}:{name}"


def trade_key(group_key: str, dispatch_id: str) -> str:
    return f"stock:trade:{group_key}:{dispatch_id}"


def register_key(group_key: str, owner: str) -> str:
    return f"company:register:{group_key}:{owner}"


def settle_key(group_key: str, code: str, date: str) -> str:
    return f"company:settle:{group_key}:{code}:{date}"


def season_key(group_key: str, season: str, rank: int) -> str:
    return f"stock:season:{group_key}:{season}:{rank}"
