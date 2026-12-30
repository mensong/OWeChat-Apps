"""结婚系统处理器。"""
from __future__ import annotations

import math
from datetime import timedelta

from .. import replies
from ..util import fmt_iso, parse_iso
from .charm import effective_charm


def _gift_amount(ctx, charm: float) -> int:
    """彩礼 = 对象魅力 × 基数 × 随机系数，向上取整并保证最低值。"""
    factor = ctx.rng.uniform(ctx.cfg.get("marriage_gift_random_min"),
                             ctx.cfg.get("marriage_gift_random_max"))
    raw = charm * ctx.cfg.get("marriage_gift_base") * factor
    return max(ctx.cfg.get("marriage_min_gift"), math.ceil(raw))


def _chance(ctx, kind: str, actor: float, target: float) -> float:
    if actor > target:
        return ctx.cfg.get(f"marriage_{kind}_chance_win")
    if actor < target:
        return ctx.cfg.get(f"marriage_{kind}_chance_lose")
    return ctx.cfg.get(f"marriage_{kind}_chance_equal")


def _roll(ctx, chance: float) -> bool:
    return ctx.rng.uniform(0.0, 1.0) < chance


def _auto_marry(ctx) -> bool:
    return _roll(ctx, ctx.cfg.get("marriage_auto_chance"))


def _settle(ctx, group: str, payer: str, target: str, price: int,
            ts: str, prefix: str = "") -> str:
    """成婚：托管彩礼归对象、双方互设配偶、清除求婚。"""
    ctx.store.adjust_coins(group, target, price, "marriage", payer, ts)
    ctx.store.set_spouse(group, payer, target, ts, paid=price)
    ctx.store.set_spouse(group, target, payer, ts, paid=0)
    ctx.store.drop_proposal(group, target)
    return replies.marriage_blessing(payer, target, price,
                                     ctx.cfg.get("marriage_blessing"), prefix)


def _divorce_state(ctx, group: str, player):
    """返回 (配偶, 付彩礼方, 收彩礼方, 彩礼金额)；无配偶返回 None。"""
    spouse = ctx.store.get_player(group, player.spouse)
    if spouse is None:
        return None
    if player.marriage_paid > 0:
        payer, receiver, price = player.name, spouse.name, player.marriage_paid
    elif spouse.marriage_paid > 0:
        payer, receiver, price = spouse.name, player.name, spouse.marriage_paid
    else:
        payer, receiver, price = player.name, spouse.name, 0
    return spouse, payer, receiver, price


def _refund_amount(price: int, rate: float) -> int:
    return math.ceil(price * rate)


def _divorce_limit_error(ctx, group: str, player, now):
    hours = ctx.cfg.get("divorce_min_marriage_hours")
    if hours > 0 and player.married_at:
        elapsed = (now - parse_iso(player.married_at)).total_seconds()
        need = hours * 3600
        if elapsed < need:
            remaining = math.ceil((need - elapsed) / 60)
            return f"退婚失败：结婚满 {hours} 小时后才能退婚，还需 {remaining} 分钟。"
    limit = ctx.cfg.get("divorce_max_per_day")
    if limit > 0:
        count, _ = ctx.store.get_daily(group, now.date().isoformat(), player.name,
                                       "divorce")
        if count >= limit:
            return f"今天的退婚次数已用完（{limit} 次）。"
    return None


def _clear_marriage(ctx, group: str, a: str, b: str, ts: str) -> None:
    ctx.store.set_spouse(group, a, None, ts)
    ctx.store.set_spouse(group, b, None, ts)
    ctx.store.drop_divorce_requests_between(group, a, b)


def divorce(ctx, group: str, sender: str) -> str:
    """提出退婚：需要配偶回复「同意」，同意后退还部分彩礼。"""
    now = ctx.now()
    ts = fmt_iso(now)
    me = ctx.store.get_player(group, sender)
    if me is None or not me.spouse:
        return "退婚失败：你当前没有婚姻。"
    state = _divorce_state(ctx, group, me)
    if state is None:
        ctx.store.set_spouse(group, sender, None, ts)
        return "退婚失败：找不到你的配偶，婚姻关系已清理。"
    spouse, _payer, _receiver, price = state
    err = _divorce_limit_error(ctx, group, me, now)
    if err:
        return err
    if ctx.store.divorce_request_by_requester(group, sender) is not None:
        return f"退婚失败：你已经向 {spouse.name} 提过退婚，等待对方回复。"
    if ctx.store.get_divorce_request(group, sender) is not None:
        return "退婚失败：对方已经向你提出退婚，请回复「同意」或「拒绝」。"
    rate = ctx.cfg.get("divorce_refund_rate_consent")
    refund = _refund_amount(price, rate)
    ctx.store.create_divorce_request(group, spouse.name, sender, ts)
    ctx.store.incr_daily(group, now.date().isoformat(), sender, "divorce", 1, 0)
    return replies.divorce_requested(sender, spouse.name, refund, rate)


def _accept_divorce(ctx, group: str, sender: str, request) -> str:
    now = ctx.now()
    ts = fmt_iso(now)
    me = ctx.store.get_player(group, sender)
    other = ctx.store.get_player(group, request.requester)
    if me is None or other is None or me.spouse != request.requester:
        ctx.store.drop_divorce_request(group, sender)
        return "退婚请求已失效。"
    state = _divorce_state(ctx, group, me)
    if state is None:
        ctx.store.drop_divorce_request(group, sender)
        return "退婚请求已失效。"
    spouse, payer, receiver, price = state
    rate = ctx.cfg.get("divorce_refund_rate_consent")
    refund = _refund_amount(price, rate)
    payer_player = ctx.store.get_player(group, payer)
    receiver_player = ctx.store.get_player(group, receiver)
    if payer_player is None or receiver_player is None:
        ctx.store.drop_divorce_request(group, sender)
        return "退婚请求已失效。"
    if refund and receiver_player.coins < refund:
        return (f"退婚失败：{receiver} 需要退还彩礼 {refund} 金币，"
                f"当前只有 {receiver_player.coins} 金币。")
    if refund:
        ctx.store.adjust_coins(group, receiver, -refund, "divorce", payer, ts)
        ctx.store.adjust_coins(group, payer, refund, "divorce", receiver, ts)
    _clear_marriage(ctx, group, payer, receiver, ts)
    return replies.divorce_accepted(sender, request.requester, payer, receiver,
                                    refund, rate)


def force_divorce(ctx, group: str, sender: str) -> str:
    """强行退婚：不用对方同意，全额退还彩礼并支付分手费。"""
    now = ctx.now()
    ts = fmt_iso(now)
    me = ctx.store.get_player(group, sender)
    if me is None or not me.spouse:
        return "强行退婚失败：你当前没有婚姻。"
    state = _divorce_state(ctx, group, me)
    if state is None:
        ctx.store.set_spouse(group, sender, None, ts)
        return "强行退婚失败：找不到你的配偶，婚姻关系已清理。"
    spouse, payer, receiver, price = state
    err = _divorce_limit_error(ctx, group, me, now)
    if err:
        return err.replace("退婚失败", "强行退婚失败", 1)
    rate = ctx.cfg.get("divorce_refund_rate_force")
    refund = _refund_amount(price, rate)
    fee = ctx.cfg.get("divorce_force_fee")
    receiver_player = ctx.store.get_player(group, receiver)
    payer_player = ctx.store.get_player(group, payer)
    if receiver_player is None or payer_player is None:
        ctx.store.set_spouse(group, sender, None, ts)
        return "强行退婚失败：找不到配偶数据，婚姻关系已清理。"
    receiver_need = refund
    sender_need = fee + (refund if receiver == sender else 0)
    if receiver_player.coins < receiver_need:
        if receiver == sender:
            return (f"强行退婚失败：你需要退还彩礼 {refund} 金币并支付分手费 "
                    f"{fee} 金币，当前 {receiver_player.coins} 金币。")
        return (f"强行退婚失败：{receiver} 需要退还彩礼 {refund} 金币，"
                f"当前只有 {receiver_player.coins} 金币。")
    if me.coins < sender_need:
        return (f"强行退婚失败：你需要支付分手费 {fee} 金币，"
                f"当前 {me.coins} 金币。")
    if refund:
        ctx.store.adjust_coins(group, receiver, -refund, "divorce", payer, ts)
        ctx.store.adjust_coins(group, payer, refund, "divorce", receiver, ts)
    if fee:
        other = spouse.name
        ctx.store.adjust_coins(group, sender, -fee, "divorce", other, ts)
        ctx.store.adjust_coins(group, other, fee, "divorce", sender, ts)
    _clear_marriage(ctx, group, payer, receiver, ts)
    return replies.divorce_forced(sender, spouse.name, payer, receiver, refund, fee)


def _target_player(ctx, group: str, name: str, ts: str):
    return ctx.store.get_or_create_target(
        group, name, ts, ctx.cfg.get("auto_create_target"))


def propose(ctx, group: str, sender: str, target_name: str) -> str:
    if target_name == sender:
        return "求婚失败：不能向自己求婚。"
    now = ctx.now()
    ts = fmt_iso(now)
    me = ctx.store.get_player(group, sender)
    target = _target_player(ctx, group, target_name, ts)
    if target is None:
        return replies.NOT_FOUND_REPLY.format(target=target_name)
    if me is None:
        return replies.ERROR_REPLY
    if me.spouse:
        return "求婚失败：你已经有配偶了。"
    if target.spouse:
        return f"求婚失败：{target.name} 已经有配偶了。"
    if ctx.store.get_proposal(group, target.name) is not None:
        return f"求婚失败：{target.name} 已经有一个待处理的求婚。"
    if ctx.store.proposal_by_proposer(group, sender) is not None:
        return "求婚失败：你已有待处理的求婚，请等待对方回复。"
    charm, _anchor = effective_charm(ctx, group, target, now)
    price = _gift_amount(ctx, charm)
    if me.coins < price:
        return f"求婚失败：彩礼需要 {price} 金币，当前 {me.coins} 金币。"
    ctx.store.adjust_coins(group, sender, -price, "propose", target.name, ts)
    ctx.store.create_proposal(group, target.name, sender, price, ts)
    if _auto_marry(ctx):
        return _settle(ctx, group, sender, target.name, price, ts, "天赐良缘，")
    return replies.propose_pending(sender, target.name, price)


def accept(ctx, group: str, sender: str) -> str:
    request = ctx.store.get_divorce_request(group, sender)
    if request is not None:
        return _accept_divorce(ctx, group, sender, request)
    proposal = ctx.store.get_proposal(group, sender)
    if proposal is None:
        return "没有待处理的求婚或退婚请求。"
    now = ctx.now()
    ts = fmt_iso(now)
    proposer = ctx.store.get_player(group, proposal.proposer)
    if proposer is None:
        ctx.store.drop_proposal(group, sender)
        return "求婚已作废。"
    if proposer.spouse:
        ctx.store.adjust_coins(group, proposal.proposer, proposal.bride_price,
                               "marriage_refund", sender, ts)
        ctx.store.drop_proposal(group, sender)
        return f"求婚已作废：{proposal.proposer} 已有配偶，彩礼已退回。"
    return _settle(ctx, group, proposal.proposer, sender, proposal.bride_price, ts)


def reject(ctx, group: str, sender: str) -> str:
    request = ctx.store.get_divorce_request(group, sender)
    if request is not None:
        ctx.store.drop_divorce_request(group, sender)
        return replies.divorce_rejected(request.requester, sender)
    proposal = ctx.store.get_proposal(group, sender)
    if proposal is None:
        return "没有待处理的求婚或退婚请求。"
    ts = fmt_iso(ctx.now())
    ctx.store.adjust_coins(group, proposal.proposer, proposal.bride_price,
                           "marriage_refund", sender, ts)
    ctx.store.mark_rejected(group, sender, ts)
    return replies.reject_ok(sender, proposal.proposer, proposal.bride_price,
                             ctx.cfg.get("marriage_force_window_minutes"))


def steal(ctx, group: str, sender: str) -> str:
    proposal = ctx.store.latest_pending(group)
    if proposal is None:
        return "抢婚失败：当前没有进行中的求婚。"
    if sender == proposal.target:
        return "抢婚失败：不能抢自己的求婚。"
    if sender == proposal.proposer:
        return "抢婚失败：这就是你自己的求婚。"
    now = ctx.now()
    ts = fmt_iso(now)
    me = ctx.store.get_player(group, sender)
    target = ctx.store.get_player(group, proposal.target)
    if me is None or target is None:
        return replies.ERROR_REPLY
    if me.spouse:
        return "抢婚失败：你已经有配偶了。"
    if target.spouse:
        return f"抢婚失败：{target.name} 已经有配偶了。"
    if ctx.store.proposal_by_proposer(group, sender) is not None:
        return "抢婚失败：你已有待处理的求婚。"
    charm_me, _a = effective_charm(ctx, group, me, now)
    charm_target, _b = effective_charm(ctx, group, target, now)
    price = _gift_amount(ctx, charm_target)
    if me.coins < price:
        return f"抢婚失败：彩礼需要 {price} 金币，当前 {me.coins} 金币。"
    if not _roll(ctx, _chance(ctx, "steal", charm_me, charm_target)):
        return replies.steal_fail(sender, target.name, proposal.proposer)
    ctx.store.adjust_coins(group, proposal.proposer, proposal.bride_price,
                           "marriage_refund", sender, ts)
    ctx.store.adjust_coins(group, sender, -price, "propose", target.name, ts)
    ctx.store.replace_proposal(group, target.name, sender, price, ts)
    if _auto_marry(ctx):
        return _settle(ctx, group, sender, target.name, price, ts, "抢婚成功，")
    return replies.steal_ok(sender, target.name, price, proposal.proposer)


def force(ctx, group: str, sender: str) -> str:
    now = ctx.now()
    ts = fmt_iso(now)
    window = ctx.cfg.get("marriage_force_window_minutes") * 60
    proposal = ctx.store.latest_forceable(
        group, fmt_iso(now - timedelta(seconds=window)))
    if proposal is None:
        return "逼婚失败：当前没有可逼婚的求婚。"
    if sender == proposal.target:
        return "逼婚失败：不能逼迫自己。"
    me = ctx.store.get_player(group, sender)
    target = ctx.store.get_player(group, proposal.target)
    if me is None or target is None:
        return replies.ERROR_REPLY
    if me.spouse:
        return "逼婚失败：你已经有配偶了。"
    if target.spouse:
        return f"逼婚失败：{target.name} 已经有配偶了。"
    if sender != proposal.proposer \
            and ctx.store.proposal_by_proposer(group, sender) is not None:
        return "逼婚失败：你已有待处理的求婚。"
    charm_me, _a = effective_charm(ctx, group, me, now)
    charm_target, _b = effective_charm(ctx, group, target, now)
    # 自己发起的待处理求婚：彩礼已在托管，直接结算，不重复扣款
    escrow_mine = proposal.status == "pending" and proposal.proposer == sender
    if escrow_mine:
        price = proposal.bride_price
    else:
        price = _gift_amount(ctx, charm_target)
        if me.coins < price:
            return f"逼婚失败：彩礼需要 {price} 金币，当前 {me.coins} 金币。"
    if not _roll(ctx, _chance(ctx, "force", charm_me, charm_target)):
        return replies.force_fail(target.name, proposal.status == "rejected")
    if not escrow_mine:
        if proposal.status == "pending":
            ctx.store.adjust_coins(group, proposal.proposer, proposal.bride_price,
                                   "marriage_refund", sender, ts)
        ctx.store.adjust_coins(group, sender, -price, "propose", target.name, ts)
    return _settle(ctx, group, sender, target.name, price, ts, "逼婚成功，")


def my_spouse(ctx, group: str, sender: str, subject: str | None = None) -> str:
    name = subject or sender
    player = ctx.store.get_player(group, name)
    if player is None or not player.spouse:
        return replies.my_spouse(name, None, None, 0)
    price = 0
    state = _divorce_state(ctx, group, player)
    if state is not None:
        price = state[3]
    return replies.my_spouse(name, player.spouse, player.married_at, price)


def couple_rank(ctx, group: str) -> str:
    return replies.couple_rank(ctx.store.married_pairs(group, 10))


def help(ctx, group: str) -> str:
    return replies.marriage_help(ctx.cfg.get("marriage_force_window_minutes"))
