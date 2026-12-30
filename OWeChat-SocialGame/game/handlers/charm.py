"""魅力系统处理器。"""
from __future__ import annotations

from .. import replies
from ..util import fmt_iso


def effective_charm(ctx, group: str, player, now=None) -> tuple[float, str]:
    """惰性魅力衰减由数据服务统一结算，返回 (当前魅力, 衰减锚点)。"""
    if now is None:
        now = ctx.now()
    return ctx.store.effective_charm(group, player.name, fmt_iso(now))


def my_charm(ctx, group: str, sender: str, subject: str | None = None) -> str:
    name = subject or sender
    player = ctx.store.get_player(group, name)
    if player is None:
        return replies.my_charm(name, ctx.store.settings()["charm_base"],
                                None, 0)
    charm, _anchor = effective_charm(ctx, group, player)
    rank = None
    if not player.is_phantom and player.last_signin_date:
        rank = ctx.store.charm_rank_position(group, charm)
    return replies.my_charm(name, charm, rank, player.total_charm_gained)


def charm_rank(ctx, group: str) -> str:
    entries = ctx.store.charm_rank(group, 10)
    return replies.charm_rank(entries)


def help(ctx, group: str) -> str:
    settings = ctx.store.settings()
    return replies.charm_help(settings["charm_base"],
                              settings["charm_decay_period_days"],
                              settings["charm_decay_rate"])
