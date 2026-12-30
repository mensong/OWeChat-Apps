"""打劫处理器：金币在玩家之间转移，不新增。"""
from __future__ import annotations

import math

from .. import replies
from ..util import fmt_iso, parse_iso
from .charm import effective_charm

CHARM_EDGE = 1.3


def _chance(ctx, mugger: float, target: float) -> float:
    if mugger > target * CHARM_EDGE:
        return ctx.cfg.get("rob_chance_win")
    if target > mugger * CHARM_EDGE:
        return ctx.cfg.get("rob_chance_lose")
    return ctx.cfg.get("rob_chance_equal")


def rob(ctx, group: str, sender: str, target_name: str) -> str:
    if target_name == sender:
        return "打劫失败：不能打劫自己。"
    now = ctx.now()
    ts = fmt_iso(now)
    today = now.date().isoformat()
    target = ctx.store.resolve_player(group, target_name)
    if target is None:
        return replies.NOT_FOUND_REPLY.format(target=target_name)
    if target.is_phantom:
        return f"打劫失败：{target.name} 还没在群里说过话，身上没钱可抢。"
    player = ctx.store.get_player(group, sender)
    cooldown = ctx.cfg.get("rob_cooldown_minutes") * 60
    if player.last_rob_at:
        elapsed = (now - parse_iso(player.last_rob_at)).total_seconds()
        if elapsed < cooldown:
            remaining = math.ceil((cooldown - elapsed) / 60)
            return f"你刚打劫过，{remaining} 分钟后再来。"
    rob_limit = ctx.cfg.get("rob_max_per_day")
    count, _ = ctx.store.get_daily(group, today, sender, "rob")
    if count >= rob_limit:
        return f"今天的打劫次数已用完（{rob_limit} 次）。"
    robbed_limit = ctx.cfg.get("rob_robbed_max_per_day")
    robbed_count, _ = ctx.store.get_daily(group, today, target.name, "robbed")
    if robbed_count >= robbed_limit:
        return f"{target.name} 今天已经被抢够了，放过人家吧。"

    mugger_charm, _ = effective_charm(ctx, group, player, now)
    target_charm, _ = effective_charm(ctx, group, target, now)
    chance = _chance(ctx, mugger_charm, target_charm)

    if ctx.rng.uniform(0.0, 1.0) < chance:
        target = ctx.store.get_player(group, target.name)
        if target.coins <= 0:
            reply = f"打劫失败：{target.name} 身上一个金币都没有。"
        else:
            rate = ctx.rng.uniform(ctx.cfg.get("rob_loot_rate_min"),
                                   ctx.cfg.get("rob_loot_rate_max"))
            loot = max(1, math.ceil(target.coins * rate))
            cap = ctx.cfg.get("rob_loot_max")
            if cap > 0:
                loot = min(loot, cap)
            loot = min(loot, target.coins)
            ctx.store.adjust_coins(group, target.name, -loot, "rob", sender, ts)
            balance = ctx.store.adjust_coins(group, sender, loot, "rob", target.name, ts)
            ctx.store.incr_daily(group, today, target.name, "robbed", 1, loot)
            reply = replies.rob_ok(sender, target.name, loot, balance)
    else:
        rate = ctx.cfg.get("rob_penalty_rate")
        penalty = max(ctx.cfg.get("rob_penalty_min"), math.ceil(player.coins * rate))
        penalty = min(penalty, ctx.cfg.get("rob_penalty_max"), player.coins)
        if penalty > 0:
            ctx.store.adjust_coins(group, sender, -penalty, "rob", target.name, ts)
            ctx.store.adjust_coins(group, target.name, penalty, "rob", sender, ts)
        balance = ctx.store.get_player(group, sender).coins
        reply = replies.rob_fail(sender, target.name, penalty, balance)

    ctx.store.set_player_field(group, sender, "last_rob_at", ts)
    ctx.store.incr_daily(group, today, sender, "rob", 1, 0)
    return reply
