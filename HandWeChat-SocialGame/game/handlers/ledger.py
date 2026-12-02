"""金币/魅力流水与流水总结。"""
from __future__ import annotations

from datetime import timedelta

from .. import replies
from ..util import fmt_iso


def _period(period: str, now) -> tuple[str, str, str]:
    """返回 (展示名, since ISO, until ISO)。"""
    if period == "week":
        since = (now - timedelta(days=now.weekday())).replace(
            hour=0, minute=0, second=0, microsecond=0)
        label = "本周"
    elif period == "month":
        since = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        label = "本月"
    elif period == "7d":
        since = now - timedelta(days=7)
        label = "近 7 天"
    elif period == "30d":
        since = now - timedelta(days=30)
        label = "近 30 天"
    else:
        since = now.replace(hour=0, minute=0, second=0, microsecond=0)
        label = "今日"
    return label, fmt_iso(since), fmt_iso(now)


def coin_ledger(ctx, group: str, sender: str, subject: str | None = None) -> str:
    name = subject or sender
    if ctx.store.get_player(group, name) is None:
        return replies.NOT_FOUND_REPLY.format(target=name)
    entries = ctx.store.ledger(group, name, "coins", limit=10, actor_only=True)
    return replies.coin_ledger(name, entries)


def coin_summary(ctx, group: str, sender: str, period: str,
                 subject: str | None = None) -> str:
    name = subject or sender
    player = ctx.store.get_player(group, name)
    if player is None:
        return replies.NOT_FOUND_REPLY.format(target=name)
    label, since, until = _period(period, ctx.now())
    summary = ctx.store.ledger_summary(
        group, name, "coins", since, until, actor_only=True)
    return replies.coin_ledger_summary(name, label, summary, player.coins)


def charm_ledger(ctx, group: str, sender: str,
                 subject: str | None = None) -> str:
    name = subject or sender
    if ctx.store.get_player(group, name) is None:
        return replies.NOT_FOUND_REPLY.format(target=name)
    entries = ctx.store.ledger(group, name, "charm", limit=10, actor_only=True)
    return replies.charm_ledger(name, entries)


def charm_summary(ctx, group: str, sender: str, period: str,
                  subject: str | None = None) -> str:
    name = subject or sender
    player = ctx.store.get_player(group, name)
    if player is None:
        return replies.NOT_FOUND_REPLY.format(target=name)
    label, since, until = _period(period, ctx.now())
    summary = ctx.store.ledger_summary(
        group, name, "charm", since, until, actor_only=True)
    lifetime = ctx.store.ledger_summary(
        group, name, "charm", None, None, actor_only=True)
    return replies.charm_ledger_summary(
        name, label, summary, player.total_charm_gained, lifetime["first_ts"])
