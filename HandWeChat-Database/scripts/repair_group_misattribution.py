"""一次性修正 WeChatBot 换群期间的错记数据。

场景：2026-11-30 两次换群后，GroupTracker 的 10 秒去抖未确认新群：
- 21:02:31 的聊天收入（+10）应属 888种田大队，却记到 测试群聊/吃饭；
- 21:11:10 的“签到”应属 测试群聊，却记到 888种田大队，并误建了
  888/是你的益达 玩家、发了 +10 聊天收入和 +1000 签到奖励。
  该玩家在正确群里当天已签到，所以 +1000 应撤销，只保留 +10 聊天收入。

默认只做校验和打印（dry-run）；加 --apply 才写库。脚本在单个事务内执行，
任何前置条件不满足都会回滚。
"""
from __future__ import annotations

import argparse
import sqlite3
import sys

DATE = "2026-11-30"
W1_TS = "2026-11-30T21:02:31"
W2_TS = "2026-11-30T21:11:10"


def one(conn: sqlite3.Connection, sql: str, params=()):
    return conn.execute(sql, params).fetchone()


def fail(message: str) -> None:
    raise RuntimeError(message)


def preconditions(conn: sqlite3.Connection) -> None:
    r = one(conn, "select group_key,actor,amount,reason,ts,balance_after "
                  "from coin_ledger where id=3934")
    if not r or r["group_key"] != "测试群聊" or r["actor"] != "吃饭" \
            or r["amount"] != 10 or r["reason"] != "chat" \
            or not r["ts"].startswith(W1_TS) or r["balance_after"] != 1429:
        fail(f"W1 流水前置条件不满足: {dict(r) if r else None}")
    p = one(conn, "select coins,last_seen_at from players "
                  "where group_key='测试群聊' and name='吃饭'")
    if not p or p["coins"] != 1429 or not p["last_seen_at"].startswith(W1_TS):
        fail(f"W1 错记玩家前置条件不满足: {dict(p) if p else None}")
    p = one(conn, "select coins from players "
                  "where group_key='888种田大队' and name='吃饭'")
    if not p or p["coins"] != 5072:
        fail(f"W1 正确玩家前置条件不满足: {dict(p) if p else None}")

    r35 = one(conn, "select group_key,actor,amount,reason,ts,balance_after "
                    "from coin_ledger where id=3935")
    r36 = one(conn, "select group_key,actor,amount,reason,ts,balance_after "
                    "from coin_ledger where id=3936")
    if not r35 or r35["group_key"] != "888种田大队" \
            or r35["actor"] != "是你的益达" or r35["amount"] != 10 \
            or r35["reason"] != "chat" or not r35["ts"].startswith(W2_TS) \
            or r35["balance_after"] != 1010:
        fail(f"W2 聊天流水前置条件不满足: {dict(r35) if r35 else None}")
    if not r36 or r36["group_key"] != "888种田大队" \
            or r36["actor"] != "是你的益达" or r36["amount"] != 1000 \
            or r36["reason"] != "signin" or not r36["ts"].startswith(W2_TS) \
            or r36["balance_after"] != 2010:
        fail(f"W2 签到流水前置条件不满足: {dict(r36) if r36 else None}")
    false_player = one(conn, "select coins,created_at from players "
                             "where group_key='888种田大队' and name='是你的益达'")
    if not false_player or false_player["coins"] != 2010 \
            or not false_player["created_at"].startswith(W2_TS):
        fail(f"W2 误建玩家前置条件不满足: {dict(false_player) if false_player else None}")
    refs = one(conn, "select count(*) as n from players "
                     "where group_key='888种田大队' "
                     "and (master='是你的益达' or spouse='是你的益达')")
    if refs["n"] != 0:
        fail(f"W2 误建玩家仍被 {refs['n']} 个玩家引用")
    p = one(conn, "select coins from players "
                  "where group_key='测试群聊' and name='是你的益达'")
    if not p or p["coins"] != 20208:
        fail(f"W2 正确玩家前置条件不满足: {dict(p) if p else None}")


def apply(conn: sqlite3.Connection) -> None:
    # W1：21:02 的 +10 聊天收入从 测试群聊/吃饭 移到 888/吃饭
    conn.execute("update coin_ledger set group_key='888种田大队', "
                 "balance_after=5082 where id=3934")
    conn.execute("update players set coins=1419, "
                 "last_seen_at='2026-11-28T00:53:49+08:00', updated_at=NULL "
                 "where group_key='测试群聊' and name='吃饭'")
    conn.execute("update players set coins=5082, "
                 "last_seen_at='2026-11-30T21:02:31+08:00', "
                 "updated_at='2026-11-30T21:02:31+08:00' "
                 "where group_key='888种田大队' and name='吃饭'")
    conn.execute("delete from daily_counters where group_key='测试群聊' "
                 f"and date='{DATE}' and name='吃饭' and action in ('msg','chat')")
    for action, amount in (("msg", 0), ("chat", 10)):
        conn.execute(
            "insert into daily_counters(group_key,date,name,action,count,amount) "
            "values('888种田大队',?,'吃饭',?,1,?) "
            "on conflict(group_key,date,name,action) do update set "
            "count=count+1, amount=amount+excluded.amount",
            (DATE, action, amount),
        )

    # W2：撤销误建的 888/是你的益达 与 +1000 签到奖励；
    #     只把 +10 聊天收入移到 测试群聊/是你的益达
    conn.execute("delete from players where group_key='888种田大队' "
                 "and name='是你的益达'")
    conn.execute("delete from daily_counters where group_key='888种田大队' "
                 f"and date='{DATE}' and name='是你的益达'")
    conn.execute("delete from coin_ledger where id=3936")
    conn.execute("update coin_ledger set group_key='测试群聊', "
                 "balance_after=20218 where id=3935")
    conn.execute("update players set coins=20218, "
                 "last_seen_at='2026-11-30T21:11:10+08:00', "
                 "updated_at='2026-11-30T21:11:10+08:00' "
                 "where group_key='测试群聊' and name='是你的益达'")
    for action, amount in (("msg", 0), ("chat", 10)):
        conn.execute(
            "insert into daily_counters(group_key,date,name,action,count,amount) "
            "values('测试群聊',?,'是你的益达',?,1,?) "
            "on conflict(group_key,date,name,action) do update set "
            "count=count+1, amount=amount+excluded.amount",
            (DATE, action, amount),
        )


def verify(conn: sqlite3.Connection) -> list[tuple[str, bool, dict]]:
    checks = []
    r = one(conn, "select group_key,balance_after from coin_ledger where id=3934")
    checks.append(("流水 3934 移到 888 / 5082",
                   r["group_key"] == "888种田大队" and r["balance_after"] == 5082,
                   dict(r)))
    r = one(conn, "select coins,last_seen_at from players "
                  "where group_key='测试群聊' and name='吃饭'")
    checks.append(("测试群聊/吃饭 1419",
                   r["coins"] == 1419 and r["last_seen_at"].startswith("2026-11-28"),
                   dict(r)))
    r = one(conn, "select coins,last_seen_at from players "
                  "where group_key='888种田大队' and name='吃饭'")
    checks.append(("888/吃饭 5082",
                   r["coins"] == 5082 and r["last_seen_at"].startswith(W1_TS),
                   dict(r)))
    r = one(conn, "select count(*) as n from players "
                  "where group_key='888种田大队' and name='是你的益达'")
    checks.append(("888/是你的益达 已删除", r["n"] == 0, dict(r)))
    r = one(conn, "select group_key,balance_after from coin_ledger where id=3935")
    checks.append(("流水 3935 移到 测试群聊 / 20218",
                   r["group_key"] == "测试群聊" and r["balance_after"] == 20218,
                   dict(r)))
    r = one(conn, "select count(*) as n from coin_ledger where id=3936")
    checks.append(("签到流水 3936 已删除", r["n"] == 0, dict(r)))
    r = one(conn, "select coins,last_seen_at from players "
                  "where group_key='测试群聊' and name='是你的益达'")
    checks.append(("测试群聊/是你的益达 20218",
                   r["coins"] == 20218 and r["last_seen_at"].startswith(W2_TS),
                   dict(r)))
    r = one(conn, "select count(*) as n from daily_counters "
                  f"where group_key='测试群聊' and date='{DATE}' "
                  "and name='吃饭' and action in ('msg','chat')")
    checks.append(("测试群聊/吃饭 今日计数已清除", r["n"] == 0, dict(r)))
    for action, count, amount in (("msg", 92, 0), ("chat", 92, 920)):
        r = one(conn, "select count,amount from daily_counters "
                      "where group_key='888种田大队' "
                      f"and date='{DATE}' and name='吃饭' and action=?", (action,))
        checks.append((f"888/吃饭 {action} {count}/{amount}",
                       r["count"] == count and r["amount"] == amount, dict(r)))
    for action, count, amount in (("msg", 9, 0), ("chat", 9, 90)):
        r = one(conn, "select count,amount from daily_counters "
                      "where group_key='测试群聊' "
                      f"and date='{DATE}' and name='是你的益达' and action=?", (action,))
        checks.append((f"测试群聊/是你的益达 {action} {count}/{amount}",
                       r["count"] == count and r["amount"] == amount, dict(r)))
    return checks


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="修正换群错记数据")
    parser.add_argument("--db", required=True, help="WeChatBot 的 game.db")
    parser.add_argument("--apply", action="store_true", help="实际写库")
    args = parser.parse_args(argv)

    conn = sqlite3.connect(args.db, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("BEGIN IMMEDIATE")
    try:
        preconditions(conn)
        if not args.apply:
            print("前置校验通过；dry-run 不写库。")
            conn.execute("ROLLBACK")
            return 0
        apply(conn)
        checks = verify(conn)
        for name, passed, value in checks:
            print(("  OK  " if passed else "  FAIL"), name, value)
        if not all(passed for _, passed, _ in checks):
            raise RuntimeError("后置校验失败，已回滚")
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        pass

    print("players:", one(conn, "select count(*) as n from players")["n"],
          "coins:", one(conn, "select coalesce(sum(coins),0) as n from players")["n"],
          "ledger:", one(conn, "select count(*) as n from coin_ledger")["n"])
    conn.close()
    print("repair OK")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"repair failed: {exc}", file=sys.stderr)
        raise
