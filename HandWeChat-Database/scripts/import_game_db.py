"""把 WeChatBot 的 game.db 迁移为 HandWeChat-Database 数据库。

用法：
    python scripts/import_game_db.py --source ../WeChatBot/data/game.db \
        --target data/handwechat.db \
        --game-config ../WeChatBot/config/game_config.json

脚本使用 SQLite backup API 读取含 WAL 的一致性快照，不会修改源库。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from handwechat_database.config import DEFAULT_SETTINGS
from handwechat_database.store import Store

TABLES = ("players", "gift_events", "coin_ledger", "daily_counters",
          "proposals", "divorce_requests", "red_packets", "red_packet_grabs")


def read_settings(path: str | None) -> dict:
    settings = dict(DEFAULT_SETTINGS)
    if not path:
        return settings
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise SystemExit(f"game-config 不是 JSON 对象: {path}")
    for key in settings:
        if key in raw:
            settings[key] = raw[key]
    return settings


def table_stats(conn: sqlite3.Connection, db_label: str) -> dict:
    stats = {}
    existing = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    for table in TABLES:
        if table not in existing:
            stats[table] = None
            continue
        count = conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
        item = {"rows": count}
        if table == "players":
            item["coins"] = conn.execute(
                "SELECT COALESCE(SUM(coins), 0) FROM players").fetchone()[0]
            item["charm"] = round(conn.execute(
                "SELECT COALESCE(SUM(charm), 0) FROM players").fetchone()[0], 4)
            item["groups"] = conn.execute(
                "SELECT COUNT(DISTINCT group_key) FROM players").fetchone()[0]
        stats[table] = item
    if "players" in existing:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(players)")}
        stats["players"]["legacy_columns"] = not {
            "updated_at", "last_interact_at", "spouse"} <= cols
    return stats


def print_stats(label: str, stats: dict) -> None:
    print(f"[{label}]")
    for table, item in stats.items():
        if table == "players":
            print(f"  players: rows={item['rows']} groups={item['groups']} "
                  f"coins={item['coins']} charm={item['charm']}")
        elif item is None:
            print(f"  {table}: (不存在)")
        else:
            print(f"  {table}: rows={item['rows']}")


def compare(source: dict, target: dict) -> list[str]:
    problems = []
    for table in TABLES:
        s, t = source.get(table), target.get(table)
        if s is None:
            continue
        if t is None:
            problems.append(f"{table}: 目标库缺少表")
            continue
        if s["rows"] != t["rows"]:
            problems.append(
                f"{table}: 行数不一致 source={s['rows']} target={t['rows']}")
        if table == "players":
            for key in ("coins", "charm"):
                if abs(s[key] - t[key]) > 0.001:
                    problems.append(
                        f"players.{key}: 总额不一致 source={s[key]} target={t[key]}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="迁移 WeChatBot game.db")
    parser.add_argument("--source", required=True, help="WeChatBot 的 game.db")
    parser.add_argument("--target", required=True, help="目标 handwechat.db")
    parser.add_argument("--game-config", default="",
                        help="可选：读取初始金币/魅力等配置")
    parser.add_argument("--overwrite", action="store_true",
                        help="目标已存在时覆盖")
    parser.add_argument("--dry-run", action="store_true",
                        help="只读取源库并打印统计")
    args = parser.parse_args(argv)

    source = Path(args.source)
    target = Path(args.target)
    if not source.exists():
        print(f"源库不存在: {source}", file=sys.stderr)
        return 1

    settings = read_settings(args.game_config or None)
    print("迁移配置:", json.dumps(settings, ensure_ascii=False))

    src = sqlite3.connect(str(source))
    try:
        source_stats = table_stats(src, str(source))
        print_stats("source", source_stats)
        if args.dry_run:
            return 0

        if target.exists():
            if not args.overwrite:
                print(f"目标已存在，需要 --overwrite: {target}", file=sys.stderr)
                return 1
            for suffix in ("", "-wal", "-shm"):
                p = Path(str(target) + suffix)
                if p.exists():
                    try:
                        p.unlink()
                    except PermissionError:
                        print(f"目标库正在被使用，请先停止数据服务: {p}",
                              file=sys.stderr)
                        return 1
        target.parent.mkdir(parents=True, exist_ok=True)

        dst = sqlite3.connect(str(target))
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()

    store = Store(target, settings=settings)
    try:
        store.update_settings(settings)
        stats = store.stats()
        print("目标库已初始化:", stats)
    finally:
        store.close()

    conn = sqlite3.connect(str(target))
    try:
        target_stats = table_stats(conn, str(target))
    finally:
        conn.close()
    print_stats("target", target_stats)

    problems = compare(source_stats, target_stats)
    if problems:
        print("\n校验失败:", file=sys.stderr)
        for p in problems:
            print("  - " + p, file=sys.stderr)
        return 2
    print("\n校验通过：行数与金币/魅力总额一致。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
