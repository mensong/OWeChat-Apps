"""所有回复模板。"""
from __future__ import annotations

from typing import Optional, Sequence

from .util import fmt_charm, parse_iso

ERROR_REPLY = "系统开小差了，请稍后再试。"
NOT_FOUND_REPLY = "未找到玩家「{target}」，请确认昵称是否正确。"


def service_closed(start: str, end: str) -> str:
    return f"当前时间段微信群互动游戏暂时关闭\n请在 {start}~{end} 再开心玩耍。"


_TONE_EXPECT = {"褒": 1, "贬": -1}


def fmt_delta(value) -> str:
    if float(value).is_integer():
        return f"{int(value):+d}"
    return f"{round(float(value), 1):+.1f}"


def interaction_effect(slave: str, tone: str, changes) -> str:
    """changes 为 [(字段, 变化值)]，字段取 coins/charm；语气相反时加“但…却”。"""
    expect = _TONE_EXPECT.get(tone)
    parts = []
    for field, delta in changes:
        if not delta:
            continue
        label = "金币" if field == "coins" else "魅力"
        if expect is not None and delta * expect < 0:
            parts.append(f"但 {slave} 的{label}却{fmt_delta(delta)}")
        else:
            parts.append(f"{slave} 的{label}{fmt_delta(delta)}")
    if not parts:
        return f"{slave} 这次没有任何变化。"
    return "，".join(parts)


def my_coins(sender: str, coins: int, rank: Optional[int]) -> str:
    pos = f"群内第 {rank} 名" if rank is not None else "未上榜"
    return f"我的金币：\n{sender} 当前金币 {coins}（{pos}）。"


def sign_in_ok(reward: int, streak: int, coins: int, weekly_bonus: int = 0) -> str:
    text = f"签到成功！获得 {reward} 金币（连续签到 {streak} 天）。\n"
    if weekly_bonus:
        text += f"连签 {streak} 天宝箱：额外 +{weekly_bonus} 金币！\n"
    return text + f"当前金币：{coins}。"


def sign_in_dup(sender: str) -> str:
    return f"{sender} 今天已经签到过了，明天再来吧。"


def transfer_ok(sender: str, target: str, net: int, fee: int, coins: int) -> str:
    return (f"转账成功：{sender} → {target} {net} 金币（手续费 {fee} 金币）。\n"
            f"{sender} 当前金币：{coins}。")


def coin_rank(entries: Sequence[tuple[str, int]]) -> str:
    if not entries:
        return "金币榜暂无数据。"
    lines = ["金币榜 TOP10："]
    lines += [f"{i}. {name} {coins}" for i, (name, coins) in enumerate(entries, 1)]
    return "\n".join(lines)


def coins_help(cfg) -> str:
    lines = [
        "金币系统指令：",
        "1. 我的金币 —— 查看余额与排名",
        "2. 签到 —— 每日签到领金币",
    ]
    if cfg.get("signin_weekly_bonus") > 0:
        lines.append(f"   连签每满 7 天额外奖励 {cfg.get('signin_weekly_bonus')} 金币")
    lines += [
        f"3. 打工 —— 打零工赚金币（冷却 {cfg.get('odd_job_cooldown_minutes')} 分钟，"
        f"每日 {cfg.get('odd_job_max_per_day')} 次）",
        "4. 今日任务 —— 完成日常领金币",
        "5. 抢红包 —— 抢每日群红包",
        f"6. 打劫@用户名 —— 抢劫对方金币（失败赔偿 "
        f"{cfg.get('rob_penalty_min')}~{cfg.get('rob_penalty_max')}）",
        f"7. 转账@用户名 数量 —— 转账（手续费 "
        f"{int(cfg.get('transfer_tax_rate') * 100)}%）",
        "8. 金币榜 —— 金币排行",
        "9. 金币流水 —— 查看最近金币流水",
        "10. 金币流水总结[今天/本周/本月] —— 收支汇总",
    ]
    return "\n".join(lines)


def my_charm(sender: str, charm: float, rank: Optional[int], total_gained: float) -> str:
    pos = f"群内第 {rank} 名" if rank is not None else "未上榜"
    return (f"{sender} 当前魅力值 {fmt_charm(charm)}，{pos}。\n"
            f"累计收到礼物魅力 +{fmt_charm(total_gained)}。")


def charm_rank(entries: Sequence[tuple[str, float]]) -> str:
    if not entries:
        return "魅力榜暂无数据。"
    lines = ["魅力榜 TOP10："]
    lines += [f"{i}. {name} {fmt_charm(c)}" for i, (name, c) in enumerate(entries, 1)]
    return "\n".join(lines)


def charm_help(charm_base: float, period_days: int, decay_rate: float) -> str:
    return ("魅力系统指令：\n"
            "1. 我的魅力 —— 查看魅力值与排名\n"
            "2. 魅力榜 —— 魅力排行\n"
            "3. 魅力流水 —— 查看最近魅力流水\n"
            "4. 魅力流水总结[今天/本周/本月] —— 魅力收支汇总\n"
            f"说明：收到礼物可增加魅力；超出基础值 {fmt_charm(charm_base)} 的部分每 "
            f"{period_days} 天衰减 {int(round(decay_rate * 100))}%。")


def gift_list(entries: Sequence[tuple[str, int, float]]) -> str:
    lines = ["礼物列表（价格 / 魅力）："]
    lines += [f"{name} {price} 金币 +{fmt_charm(charm)} 魅力"
              for name, price, charm in entries]
    lines.append("用法：送礼@用户名 礼物名 [数量]")
    return "\n".join(lines)


def gift_ok(sender: str, target: str, count: int, gift_name: str, cost: int,
            charm_gain: float, target_charm: float) -> str:
    return (f"{sender} 送给 {target} ×{count} {gift_name}，花费 {cost} 金币。\n"
            f"{target} 魅力 +{fmt_charm(charm_gain)}，当前魅力 {fmt_charm(target_charm)}。")


def gift_rank(days: int, senders: Sequence[tuple[str, int]],
              receivers: Sequence[tuple[str, float]]) -> str:
    lines = [f"送礼榜 TOP5（近 {days} 天）："]
    if senders:
        lines += [f"{i}. {name} {coins} 金币" for i, (name, coins) in enumerate(senders, 1)]
    else:
        lines.append("暂无数据")
    lines.append("")
    lines.append(f"收礼榜 TOP5（近 {days} 天）：")
    if receivers:
        lines += [f"{i}. {name} {fmt_charm(c)} 魅力" for i, (name, c) in enumerate(receivers, 1)]
    else:
        lines.append("暂无数据")
    return "\n".join(lines)


def gifts_help() -> str:
    return ("礼物系统指令：\n"
            "1. 礼物列表 —— 查看可送礼物\n"
            "2. 送礼@用户名 礼物名 [数量] —— 赠送礼物\n"
            "3. 礼物榜 —— 近 30 天送礼 / 收礼排行\n"
            "说明：送礼消耗金币，收礼增加魅力。")


def purchase_ok(sender: str, price: int, slaves: Sequence[str], max_display: int = 20) -> str:
    lines = [f"购买成功，花费 {price} 金币。", f"{sender}的奴隶："]
    shown = slaves[:max_display]
    lines += [f"{i}. {s}" for i, s in enumerate(shown, 1)]
    if len(slaves) > max_display:
        lines.append(f"…（共 {len(slaves)} 个）")
    return "\n".join(lines)


def slave_list(sender: str, slaves: Sequence[str], max_slaves: int,
               max_display: int = 20) -> str:
    if not slaves:
        return f"{sender} 目前没有奴隶。"
    lines = [f"{sender}的奴隶（{len(slaves)}/{max_slaves}）："]
    shown = slaves[:max_display]
    lines += [f"{i}. {s}" for i, s in enumerate(shown, 1)]
    if len(slaves) > max_display:
        lines.append(f"…（共 {len(slaves)} 个）")
    return "\n".join(lines)


def ransom_ok(sender: str, target: str, price: int, master: str) -> str:
    if price:
        return (f"{sender} 为 {target} 赎身，支付 {price} 金币。\n"
                f"{target} 已恢复自由身，{master} 获得 {price} 金币。")
    return (f"{sender} 为 {target} 赎身，没有花费金币。\n"
            f"{target} 已恢复自由身（原主人 {master}）。")


def work_report(sender: str, lines: Sequence[str], total: int, coins: int) -> str:
    body = [f"{sender}的奴隶打工："] + list(lines)
    body.append(work_total_line(total, coins))
    return "\n".join(body)


def work_line(slave: str, event_text: str, coins_delta: int) -> str:
    if coins_delta > 0:
        return f"{slave} {event_text}，为主人赚得 {coins_delta} 金币。"
    if coins_delta < 0:
        return f"{slave} {event_text}，让主人损失 {abs(coins_delta)} 金币。"
    return f"{slave} {event_text}，没有收获。"


def work_total_line(total: int, coins: int) -> str:
    if total > 0:
        return f"本次合计：+{total} 金币，当前金币 {coins}。"
    if total < 0:
        return f"本次合计：-{abs(total)} 金币，当前金币 {coins}。"
    return f"本次合计：0 金币，当前金币 {coins}。"


def slaves_help(max_slaves: int) -> str:
    return ("奴隶系统指令：\n"
            "1. 购买奴隶@用户名 —— 购买奴隶\n"
            "2. 给他自由@用户名 / 给她自由@用户名 —— 释放奴隶\n"
            "3. 奴隶打工 —— 让所有奴隶打工\n"
            "4. 我的奴隶 —— 查看我的奴隶\n"
            "5. 我要自由 —— 反抗奴隶主\n"
            "6. 调教@奴隶名 —— 与自己的奴隶互动\n"
            "7. 调教所有奴隶 —— 调教全部奴隶\n"
            "8. 赎身@奴隶名 —— 为别人的奴隶赎身\n"
            "说明：购买价格 = 目标魅力值 × 系数 × 随机系数；"
            f"每个主人最多 {max_slaves} 个奴隶。")


def propose_pending(sender: str, target: str, price: int) -> str:
    return (f"@{target} {sender} 向你求婚，彩礼 {price} 金币已由系统托管。\n"
            f"回复「同意」或「拒绝」，其他人可回复「抢婚」。[玫瑰]")


def steal_ok(sender: str, target: str, price: int, old_proposer: str) -> str:
    return (f"@{target} 抢婚成功！{sender} 抢下了对你的求婚，彩礼 {price} 金币已托管。\n"
            f"{old_proposer} 的彩礼已全额退回。\n"
            f"回复「同意」或「拒绝」，其他人仍可继续「抢婚」。[玫瑰]")


def steal_fail(sender: str, target: str, proposer: str) -> str:
    return f"抢婚失败，{target} 的求婚仍由 {proposer} 保持。"


def reject_ok(target: str, proposer: str, price: int, window_minutes: int) -> str:
    return (f"{target} 拒绝了 {proposer} 的求婚。\n"
            f"彩礼 {price} 金币已退回 {proposer}。\n"
            f"（{window_minutes} 分钟内仍可被「逼婚」）")


def force_fail(target: str, rejected: bool) -> str:
    if rejected:
        return f"逼婚失败，{target} 仍是自由身。"
    return f"逼婚失败，{target} 的求婚仍在进行中。"


def marriage_blessing(payer: str, target: str, price: int,
                      art: Sequence[str], prefix: str = "") -> str:
    lines = [f"{prefix}恭喜 {payer} 与 {target} 喜结连理！",
             f"彩礼 {price} 金币已归 {target}。"]
    lines.extend(art)
    lines.append("愿你们百年好合～")
    return "\n".join(lines)


def marriage_help(window_minutes: int) -> str:
    return ("结婚系统指令：\n"
            "1. 求婚@用户名 —— 支付彩礼向对方求婚\n"
            "2. 同意 / 拒绝 —— 回应向你发起的求婚或退婚请求\n"
            "3. 抢婚 —— 抢下别人正在进行中的求婚\n"
            f"4. 逼婚 —— 强行求婚（被拒后 {window_minutes} 分钟内仍有效）\n"
            "5. 退婚 / 离婚 —— 向配偶提出退婚，对方同意后退还 50% 彩礼\n"
            "6. 强行退婚 —— 不需要对方同意，全额退还彩礼并支付分手费\n"
            "7. 我的配偶 —— 查看配偶与结婚信息\n"
            "8. 夫妻榜 —— 本群已婚玩家排行\n"
            "说明：彩礼由系统托管，成婚归对象，被拒或超时退回；成婚需双方未婚。")


def my_spouse(name: str, spouse, married_at, price: int) -> str:
    if not spouse:
        return f"{name} 目前未婚。"
    lines = [f"{name} 的配偶：{spouse}。"]
    if married_at:
        lines.append(f"结婚时间：{str(married_at).replace('T', ' ')[:16]}")
    if price:
        lines.append(f"彩礼：{price} 金币")
    return "\n".join(lines)


def couple_rank(pairs, limit: int = 10) -> str:
    if not pairs:
        return "夫妻榜暂无数据。"
    lines = [f"夫妻榜 TOP{limit}："]
    for i, (a, b, price) in enumerate(pairs, 1):
        suffix = f"（彩礼 {price}）" if price else ""
        lines.append(f"{i}. {a} - {b}{suffix}")
    return "\n".join(lines)


def divorce_requested(sender: str, target: str, refund: int, rate: float) -> str:
    pct = int(round(rate * 100))
    lines = [f"@{target} {sender} 向你提出退婚。"]
    if refund:
        lines.append(f"同意后将退还彩礼的 {pct}%（{refund} 金币）。")
    else:
        lines.append(f"同意后将退还彩礼的 {pct}%。")
    lines.append("回复「同意」或「拒绝」。")
    return "\n".join(lines)


def divorce_accepted(target: str, requester: str, payer: str, receiver: str,
                     refund: int, rate: float) -> str:
    pct = int(round(rate * 100))
    lines = [f"{requester} 与 {target} 的婚姻已结束。"]
    if refund:
        lines.append(f"{receiver} 向 {payer} 退回彩礼 {refund} 金币（{pct}%）。")
    return "\n".join(lines)


def divorce_rejected(requester: str, target: str) -> str:
    return f"{target} 拒绝了 {requester} 的退婚申请，婚姻继续。"


def divorce_forced(initiator: str, other: str, payer: str, receiver: str,
                   refund: int, fee: int) -> str:
    lines = [f"{initiator} 强行结束了与 {other} 的婚姻。"]
    if refund:
        lines.append(f"{receiver} 退回全部彩礼 {refund} 金币给 {payer}。")
    if fee:
        lines.append(f"{initiator} 支付 {other} 分手费 {fee} 金币。")
    return "\n".join(lines)


def odd_job_ok(sender: str, event_text: str, delta: int, coins: int) -> str:
    if delta > 0:
        gain = f"赚到 {delta} 金币"
    elif delta < 0:
        gain = f"倒贴 {abs(delta)} 金币"
    else:
        gain = "没有收获"
    return f"{sender} 打零工：{event_text}，{gain}。\n当前金币：{coins}。"


def tasks_report(sender: str, rows, all_bonus: int, all_done: bool,
                 all_claimed: bool) -> str:
    """rows: [(label, progress, reward, claimed)]。"""
    lines = [f"{sender} 今日任务："]
    for label, progress, reward, claimed in rows:
        mark = "已领" if claimed else ("可领" if progress else "未完")
        state = f"奖励 {reward}" if not claimed else ""
        suffix = f"，{state}" if state else ""
        lines.append(f"[{mark}] {label}{suffix}")
    if all_claimed or all_done:
        lines.append(f"全清奖励 {all_bonus} 金币：已领取。")
    else:
        left = sum(1 for _, _, _, c in rows if not c)
        lines.append(f"全清奖励 {all_bonus} 金币：还差 {left} 项。")
    return "\n".join(lines)


def rob_ok(sender: str, target: str, loot: int, coins: int) -> str:
    return (f"{sender} 打劫 {target} 成功，抢到 {loot} 金币！\n"
            f"{sender} 当前金币：{coins}。")


def rob_fail(sender: str, target: str, penalty: int, coins: int) -> str:
    return (f"{sender} 打劫 {target} 失败，赔偿 {penalty} 金币。\n"
            f"{sender} 当前金币：{coins}。")


def redpacket_announce(total: int, pieces: int, minutes: int) -> str:
    validity = f"{minutes} 分钟内有效" if minutes > 0 else "今天抢完即止"
    return (f"群红包来啦！\n"
            f"总金额 {total} 金币，共 {pieces} 份，{validity}。\n"
            f"发送「抢红包」开抢～")


def redpacket_grab(sender: str, amount: int, pieces: int, left: int) -> str:
    if pieces <= 0:
        return f"{sender} 抢到 {amount} 金币，红包已抢完！"
    return (f"{sender} 抢到 {amount} 金币！\n"
            f"剩余 {pieces} 份 / {left} 金币。")


COIN_REASON_LABELS = {
    "chat": "聊天",
    "signin": "签到",
    "work": "打工",
    "job": "零工",
    "task": "任务",
    "daily_task": "每日任务",
    "redpacket": "红包",
    "rob": "打劫",
    "transfer": "转账",
    "gift": "礼物",
    "purchase": "购买奴隶",
    "release": "释放奴隶",
    "rebel": "反抗",
    "ransom": "赎身",
    "interaction": "调教",
    "propose": "求婚",
    "marriage": "结婚",
    "marriage_refund": "彩礼退回",
    "divorce": "退婚",
    "admin": "管理",
    "admin_set": "管理设置",
    "debug": "调试",
    "dice_bet": "骰子下注",
    "dice_win": "骰子获胜",
    "monopoly": "大富翁",
    "reward": "奖励",
    "test": "测试",
}

CHARM_REASON_LABELS = {
    "gift": "礼物",
    "interaction": "调教",
    "decay": "衰减",
    "admin_set": "管理设置",
    "update": "更新",
    "reward": "奖励",
    "monopoly": "大富翁",
    "test": "测试",
}


def _reason_label(kind: str, reason: str) -> str:
    table = COIN_REASON_LABELS if kind == "coins" else CHARM_REASON_LABELS
    return table.get(reason, reason)


def _ledger_ts(ts: str) -> str:
    try:
        return parse_iso(ts).strftime("%m-%d %H:%M")
    except (TypeError, ValueError):
        return str(ts)


def _ledger_day(ts: str) -> str:
    try:
        return parse_iso(ts).strftime("%m-%d")
    except (TypeError, ValueError):
        return str(ts)


def _signed_charm(value) -> str:
    return f"{round(float(value), 1):+.1f}"


def _ledger_amount(kind: str, value) -> str:
    if kind == "coins":
        return fmt_delta(value)
    return _signed_charm(value)


def _ledger_balance(kind: str, value) -> str:
    if kind == "coins":
        return str(int(round(float(value))))
    return fmt_charm(value)


def _ledger_line(kind: str, row: dict) -> str:
    label = _reason_label(kind, row.get("reason") or "")
    counterparty = row.get("counterparty")
    if counterparty:
        label += f"@{counterparty}"
    return (f"{_ledger_ts(row.get('ts'))} {label} "
            f"{_ledger_amount(kind, row.get('amount', 0))}"
            f"（余额 {_ledger_balance(kind, row.get('balance_after', 0))}）")


def coin_ledger(name: str, entries) -> str:
    if not entries:
        return f"{name} 暂无金币流水。"
    lines = [f"{name} 最近金币流水："]
    lines += [_ledger_line("coins", row) for row in entries[:10]]
    return "\n".join(lines)


def charm_ledger(name: str, entries) -> str:
    if not entries:
        return f"{name} 暂无魅力流水。"
    lines = [f"{name} 最近魅力流水："]
    lines += [_ledger_line("charm", row) for row in entries[:10]]
    return "\n".join(lines)


def _summary_totals(kind: str, summary: dict) -> tuple[str, str, str]:
    if kind == "coins":
        return (f"收入 +{int(summary['income'])}",
                f"支出 -{int(summary['expense'])}",
                f"净 {fmt_delta(summary['net'])}")
    return (f"增加 +{fmt_charm(summary['income'])}",
            f"减少 -{fmt_charm(summary['expense'])}",
            f"净 {_signed_charm(summary['net'])}")


def _summary_reasons(kind: str, reasons, limit: int = 5) -> str:
    parts = []
    for row in reasons[:limit]:
        label = _reason_label(kind, row.get("reason") or "")
        parts.append(
            f"{label} {_ledger_amount(kind, row.get('amount', 0))}"
            f"（{row.get('count', 0)} 笔）")
    return "、".join(parts)


def coin_ledger_summary(name: str, period_label: str, summary: dict,
                        coins: int) -> str:
    if not summary.get("count"):
        return f"{name} {period_label}暂无金币流水。\n当前金币：{coins}。"
    income, expense, net = _summary_totals("coins", summary)
    lines = [
        f"{name} {period_label}金币流水总结：",
        f"共 {summary['count']} 笔，{income}，{expense}，{net}",
    ]
    if summary.get("reasons"):
        lines.append("主要来源：" + _summary_reasons("coins", summary["reasons"]))
    lines.append(f"当前金币：{coins}。")
    return "\n".join(lines)


def charm_ledger_summary(name: str, period_label: str, summary: dict,
                         total_gained: float,
                         first_ts: Optional[str]) -> str:
    lines = []
    if summary.get("count"):
        income, expense, net = _summary_totals("charm", summary)
        lines.append(f"{name} {period_label}魅力流水总结：")
        lines.append(f"共 {summary['count']} 笔，{income}，{expense}，{net}")
        if summary.get("reasons"):
            lines.append("主要来源：" + _summary_reasons("charm", summary["reasons"]))
    else:
        lines.append(f"{name} {period_label}暂无魅力流水。")
    lines.append(f"历史累计魅力 +{fmt_charm(total_gained)}（含礼物/奖励）。")
    if first_ts:
        lines.append(f"魅力流水自 {_ledger_day(first_ts)} 起记录。")
    return "\n".join(lines)
