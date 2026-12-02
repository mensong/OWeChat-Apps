# -*- coding: utf-8 -*-
"""消息模板。

网关回复文本支持 [@群昵称] 提及语法：网关原样转发，由 HandWeChat 侧转换为微信 @ 提及。
「轮到谁报数」类提示（开局点名、非当前玩家提示、下一轮提示、超时催促）使用该语法 @ 当前玩家。
使用前提：微信「设置→快捷键→发送消息」需设为 Ctrl+Enter；昵称需与群内显示名完全一致，
OCR 识别不准时 @ 匹配会失败，此风险已确认接受。
"""

from __future__ import annotations


def m_start_ok() -> str:
    return "数字炸弹已启动！发送“报名”参加，至少3人后可发送“开始”。发送“结束数字炸弹”可强制结束。"


def m_start_dup() -> str:
    return "数字炸弹游戏正在进行中……"


def m_pin_fail() -> str:
    return "数字炸弹启动失败，请稍后重试。"


def m_no_game() -> str:
    return "当前没有进行中的数字炸弹。"


def m_join_ok(nickname: str, count: int) -> str:
    return f"【{nickname}】 报名成功，当前报名人数：{count}。"


def m_join_dup(count: int) -> str:
    return f"你已报名，当前报名人数：{count}。"


def m_cancel_ok(nickname: str, count: int) -> str:
    return f"【{nickname}】 已取消报名，当前报名人数：{count}。"


def m_cancel_missing() -> str:
    return "你当前没有报名。"


def m_not_signup_phase() -> str:
    return "当前不在报名阶段。"


def m_cannot_signup_started() -> str:
    return "游戏已开始，无法报名或取消报名。"


def m_begin_wrong_phase() -> str:
    return "当前不在报名阶段，无法开始。"


def m_begin_not_enough(min_players: int) -> str:
    return f"当前报名人数不足{min_players}人，无法开始。"


def m_begin_ok(nickname: str, position: int, range_max: int) -> str:
    return (
        f"数字炸弹已生成，本轮范围 0~{range_max}。"
        f"请 [@{nickname}]（第{position}位）开始回复 0~{range_max} 范围内的一个数。"
    )


def m_not_your_turn(current_nickname: str, low: int, high: int) -> str:
    return f"还没轮到你，当前请 [@{current_nickname}] 回复 {low}~{high} 范围内的一个数。"


def m_parse_fail(low: int, high: int) -> str:
    return f"请回复当前范围 {low}~{high} 内的一个整数。"


def m_out_of_range(low: int, high: int) -> str:
    return f"请输入当前范围 {low}~{high} 内的整数。"


def m_smaller(nickname: str, x: int, low: int, high: int) -> str:
    return f"【{nickname}】 报数 {x}，小了。当前范围 {low}~{high}。"


def m_bigger(nickname: str, x: int, low: int, high: int) -> str:
    return f"【{nickname}】 报数 {x}，大了。当前范围 {low}~{high}。"


def m_next_turn(nickname: str, position: int, low: int, high: int) -> str:
    return f"请 [@{nickname}]（第{position}位）回复 {low}~{high} 范围内的一个数。"


def m_auto_bomb(victim: str, killer: str) -> str:
    return f"【{victim}】 用户被 【{killer}】 扔了一个炸弹[炸弹]炸死。\n游戏结束"


def m_turn_remind(nickname: str, low: int, high: int) -> str:
    return f"请 [@{nickname}] 尽快报数，当前范围 {low}~{high}。"


def m_bomb_hit(nickname: str, x: int, bomb: int) -> str:
    return f"【{nickname}】 报数 {x}，踩中数字炸弹[炸弹]！炸弹数字是 {bomb}。游戏结束。"


def m_penalty(nickname: str, action: str) -> str:
    return f"惩罚[@{nickname}]：{action}。"


def m_new_game_hint() -> str:
    return "发送“启动数字炸弹”可开始新一局。"


def m_force_end() -> str:
    return "数字炸弹已结束。"


def m_signup_timeout() -> str:
    return "数字炸弹报名超时，已自动结束。"


def m_kicked_timeout(
    nickname: str, next_nickname: str, position: int, low: int, high: int
) -> str:
    return (
        f"【{nickname}】 超时未报数，已被踢出游戏[炸弹]。"
        f"请 [@{next_nickname}]（第{position}位）回复 {low}~{high} 范围内的一个数。"
    )


def m_kicked_last(nickname: str) -> str:
    return f"【{nickname}】 超时未报数，已被踢出游戏[炸弹]。仅剩1名玩家，数字炸弹已结束。"


def m_idle_timeout() -> str:
    return "数字炸弹长时间无操作，已自动结束。"


def m_help_signup(players: list, min_players: int) -> str:
    names = "、".join(players) if players else "暂无"
    return (
        f"【数字炸弹】当前阶段：报名。发送“报名”参加，“取消报名”退出，"
        f"满{min_players}人后发送“开始”开始游戏，“结束数字炸弹”可强制结束。"
        f"已报名({len(players)})：{names}"
    )


def m_help_playing(
    players: list, current_nickname: str, position: int, low: int, high: int
) -> str:
    names = "、".join(players) if players else "暂无"
    return (
        f"【数字炸弹】当前阶段：报数。当前范围 {low}~{high}，"
        f"轮到 【{current_nickname}】（第{position}位）。"
        f"“结束数字炸弹”可强制结束。已报名({len(players)})：{names}"
    )
