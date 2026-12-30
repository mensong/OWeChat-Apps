# -*- coding: utf-8 -*-
"""群消息模板。

文案中的 [大 金额] / [小 金额] 只是示例格式，不代表微信提及语法；
网关回复文本支持 [@群昵称]，本游戏暂不使用。
"""

from __future__ import annotations

FACES = ["⚀", "⚁", "⚂", "⚃", "⚄", "⚅"]

RULES = (
    "【骰子猜大小】发送「猜大小」开始；随后在 {window:.0f} 秒内发送 "
    "[大 金额] 或 [小 金额] 下注（{min_bet}~{max_bet} 金币）。\n"
    "每人每轮限一注，可改注；猜中赢 1 倍，猜错输本金。\n"
    "「结束骰子」结束并退还本轮本金。"
)


def m_start_ok(window: float, min_bet: int, max_bet: int) -> str:
    example = min(max(100, min_bet), max_bet)
    return (
        "🎲 骰子猜大小开始！\n"
        f"请在 {window:.0f} 秒内发送 [大 金额] 或 [小 金额] 下注"
        f"（单注 {min_bet}~{max_bet} 金币），例如 [大 {example}]。\n"
        "猜中赢 1 倍，猜错输本金；每人每轮限一注，可改注。\n"
        "发送「结束骰子」结束并退还本轮未开奖本金。"
    )


def m_start_dup(round_no: int) -> str:
    return f"骰子游戏正在进行中，当前第 {round_no} 轮投注。"


def m_round_open(round_no: int, window: float,
                 min_bet: int, max_bet: int) -> str:
    return (
        f"🎲 第 {round_no} 轮开始，{window:.0f} 秒内发送 "
        "[大 金额] 或 [小 金额] 下注"
        f"（单注 {min_bet}~{max_bet} 金币）。"
    )


def m_recovered(round_no: int, window: float,
                min_bet: int, max_bet: int) -> str:
    return (
        f"♻️ 已恢复骰子游戏，第 {round_no} 轮开始，{window:.0f} 秒内发送 "
        "[大 金额] 或 [小 金额] 下注"
        f"（单注 {min_bet}~{max_bet} 金币）。"
    )


def m_bet_ok(player: str, side: str, amount: int) -> str:
    return f"✅ {player} 下注【{side}】{amount} 金币。"


def m_bet_changed(player: str, side: str, amount: int) -> str:
    return f"🔄 {player} 改注【{side}】{amount} 金币。"


def m_bet_extended(seconds: float) -> str:
    return f"⏳ 本轮剩余时间已重置为 {seconds:.0f} 秒。"


def m_bet_unchanged(player: str, side: str, amount: int) -> str:
    return f"ℹ️ {player} 已下注【{side}】{amount} 金币，无需重复。"


def m_bet_invalid(min_bet: int, max_bet: int) -> str:
    return f"❌ 投注金额需在 {min_bet}~{max_bet} 金币之间。"


def m_bet_insufficient(player: str, amount: int, balance) -> str:
    if balance is None:
        current = "未知"
    else:
        current = str(balance)
    return (
        f"❌ {player} 金币不足：当前 {current}，本次投注需要 {amount}。"
        "可在群里发送「签到」领取金币。"
    )


def m_wallet_unavailable() -> str:
    return "⚠️ 金币服务暂时不可用，请稍后重试。"


def m_no_game() -> str:
    return "当前没有进行中的骰子游戏，发送「猜大小」开始。"


def m_unknown_sender() -> str:
    return "❌ 无法识别你的昵称，请稍后重试。"


def m_end_ok(refunded: int, failed: int = 0) -> str:
    text = "🛑 骰子游戏已结束。"
    if refunded:
        text += f"已退还 {refunded} 笔本轮本金。"
    if failed:
        text += f"其中 {failed} 笔退还失败，请联系管理员。"
    return text


def m_end_interrupted(refunded: int, failed: int = 0) -> str:
    text = "⚠️ 骰子游戏因连接中断已结束。"
    if refunded:
        text += f"已退还 {refunded} 笔未开奖本金。"
    if failed:
        text += f"其中 {failed} 笔退还失败，请联系管理员。"
    return text


def m_round_closed() -> str:
    return "⏱️ 本轮投注已结束，本次下注未生效。"


def m_no_bets_end() -> str:
    return "🕒 本轮无人下注，骰子游戏结束。"


def m_settle_head(round_no: int, face: str, point: int, side: str) -> str:
    return f"🎲 第 {round_no} 轮开奖：{face} {point} 点 → 【{side}】"


def m_settle_win(player: str, side: str, amount: int) -> str:
    return f"✅ {player} 押{side} {amount} → +{amount}"


def m_settle_lose(player: str, side: str, amount: int) -> str:
    return f"❌ {player} 押{side} {amount} → -{amount}"


def m_settle_payout_failed(player: str) -> str:
    return f"⚠️ {player} 金币发放失败，请联系管理员。"


def m_help(window: float, min_bet: int, max_bet: int) -> str:
    return RULES.format(
        window=window, min_bet=min_bet, max_bet=max_bet
    )
