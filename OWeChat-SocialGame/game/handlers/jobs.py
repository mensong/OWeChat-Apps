"""自由身打工处理器。"""
from __future__ import annotations

import math

from .. import replies
from ..util import fmt_iso, parse_iso, scale_coins


def odd_job(ctx, group: str, sender: str) -> str:
    now = ctx.now()
    today = now.date().isoformat()
    ts = fmt_iso(now)
    player = ctx.store.get_player(group, sender)
    if player is None:
        return "系统开小差了，请稍后再试。"
    cooldown = ctx.cfg.get("odd_job_cooldown_minutes") * 60
    if player.last_job_at:
        elapsed = (now - parse_iso(player.last_job_at)).total_seconds()
        if elapsed < cooldown:
            remaining = math.ceil((cooldown - elapsed) / 60)
            return f"你刚打完零工，{remaining} 分钟后再来。"
    count, _ = ctx.store.get_daily(group, today, sender, "job")
    limit = ctx.cfg.get("odd_job_max_per_day")
    if count >= limit:
        return f"今天的打工次数已用完（{limit} 次）。"

    events = ctx.cfg.work_events
    weights = [e.weight for e in events]
    ev = ctx.rng.weighted_choice(events, weights)
    if ev.coins_min == ev.coins_max:
        raw = ev.coins_min
    else:
        raw = ctx.rng.randint(ev.coins_min, ev.coins_max)
    coeff = ctx.cfg.get("odd_job_reward_coeff")
    cap = ctx.cfg.get("odd_job_reward_cap")
    delta = scale_coins(raw, coeff, cap)
    delta = max(delta, -player.coins)
    if delta:
        balance = ctx.store.adjust_coins(group, sender, delta, "job", None, ts)
    else:
        balance = player.coins
    ctx.store.set_player_field(group, sender, "last_job_at", ts)
    ctx.store.incr_daily(group, today, sender, "job", 1, 0)
    return replies.odd_job_ok(sender, ev.text, delta, balance)
