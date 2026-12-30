"""抢红包处理器。"""
from __future__ import annotations

from datetime import timedelta

from .. import replies
from ..util import fmt_iso, parse_iso


def grab(ctx, group: str, sender: str) -> str:
    now = ctx.now()
    today = now.date().isoformat()
    ts = fmt_iso(now)
    packet = ctx.store.get_red_packet(group, today)
    if packet is None or packet.status == "scheduled":
        return "现在还没有红包，等机器人发吧。"
    minutes = ctx.cfg.get("redpacket_grab_minutes")
    if minutes > 0 and packet.status == "open" and packet.opened_at:
        expire_at = parse_iso(packet.opened_at) + timedelta(minutes=minutes)
        if now >= expire_at:
            ctx.store.close_red_packet(packet.id)
            packet = ctx.store.get_red_packet(group, today)
    if packet.status != "open":
        return "手慢了，红包已经过期了。"
    if packet.remaining_pieces <= 0:
        return "手慢了，红包已经被抢完了。"
    grabbed = ctx.store.get_grab_amount(packet.id, sender)
    if grabbed is not None:
        return f"你已经抢过这个红包了，抢到 {grabbed} 金币。"

    pieces = packet.remaining_pieces
    left = packet.remaining_amount
    if pieces == 1:
        amount = left
    else:
        max_part = max(1, (left // pieces) * 2)
        amount = min(ctx.rng.randint(1, max_part), left - (pieces - 1))
    taken = ctx.store.take_red_packet(group, packet.id, sender, amount, ts)
    packet = ctx.store.get_red_packet(group, today)
    return replies.redpacket_grab(sender, taken, packet.remaining_pieces,
                                  packet.remaining_amount)
