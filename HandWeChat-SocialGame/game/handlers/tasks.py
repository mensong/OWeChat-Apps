"""每日任务处理器。"""
from __future__ import annotations

from .. import replies
from ..util import fmt_iso


def _count(ctx, group: str, today: str, sender: str, action: str) -> int:
    return ctx.store.get_daily(group, today, sender, action)[0]


def _claim(ctx, group: str, today: str, sender: str, key: str, reward: int,
           ts: str) -> bool:
    if _count(ctx, group, today, sender, f"task_{key}"):
        return False
    if reward:
        ctx.store.adjust_coins(group, sender, reward, "task", None, ts)
    ctx.store.incr_daily(group, today, sender, f"task_{key}", 1, 0)
    return True


def daily_tasks(ctx, group: str, sender: str) -> str:
    now = ctx.now()
    today = now.date().isoformat()
    ts = fmt_iso(now)
    cfg = ctx.cfg
    player = ctx.store.get_player(group, sender)
    chat_target = cfg.get("daily_task_chat_count")
    chat_done = _count(ctx, group, today, sender, "msg")
    entries = [
        ("signin", "签到",
         bool(player and player.last_signin_date == today),
         cfg.get("daily_task_reward_signin")),
        ("chat", f"群内发言 {chat_target} 条（今日 {chat_done} 条）",
         chat_done >= chat_target, cfg.get("daily_task_reward_chat")),
        ("gift", "送出一份礼物",
         _count(ctx, group, today, sender, "gift_spend") >= 1,
         cfg.get("daily_task_reward_gift")),
        ("job", "打工一次",
         _count(ctx, group, today, sender, "job") >= 1,
         cfg.get("daily_task_reward_job")),
        ("train", "调教一次",
         _count(ctx, group, today, sender, "interaction") >= 1,
         cfg.get("daily_task_reward_train")),
    ]

    rows = []
    for key, label, done, reward in entries:
        claimed = bool(_count(ctx, group, today, sender, f"task_{key}"))
        if done and not claimed:
            claimed = _claim(ctx, group, today, sender, key, reward, ts)
        rows.append((label, done, reward, claimed))

    all_done = all(done for _, _, done, _ in entries)
    all_claimed = all(claimed for _, _, _, claimed in rows)
    if all_done and not _count(ctx, group, today, sender, "task_all"):
        bonus = cfg.get("daily_task_all_bonus")
        if bonus:
            ctx.store.adjust_coins(group, sender, bonus, "task", None, ts)
        ctx.store.incr_daily(group, today, sender, "task_all", 1, 0)
        all_claimed = True

    return replies.tasks_report(sender, rows, cfg.get("daily_task_all_bonus"),
                                all_done, all_claimed)
