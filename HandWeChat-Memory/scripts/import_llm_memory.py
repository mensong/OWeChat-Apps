# -*- coding: utf-8 -*-
"""把 LlmChat 旧版 JSON 记忆导入 HandWeChat-Memory。

用法：
    python scripts/import_llm_memory.py ^
        --dir ../HandWeChat-LlmChat/data/memory ^
        --url http://127.0.0.1:8102 ^
        --token <admin-token>
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from handwechat_memory.client import (  # noqa: E402
    ClientError,
    HttpTransport,
    MemoryClient,
)


def _digest(*parts: str) -> str:
    raw = "|".join(parts).encode("utf-8")
    return hashlib.sha1(raw).hexdigest()[:16]


def _convert(chat: str, data: dict) -> list[dict]:
    messages: list[dict] = []
    raw_messages = data.get("messages")
    if not isinstance(raw_messages, list):
        return messages
    for index, item in enumerate(raw_messages):
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        content = item.get("content")
        if role not in ("user", "assistant") or not isinstance(content, str):
            continue
        ts = str(item.get("ts") or "")
        digest = _digest(chat, str(index), content, ts)
        message = {
            "role": role,
            "content": content,
            "sender": str(item.get("sender") or ""),
            "ts": ts,
            "app_id": str(item.get("app_id") or ""),
            "source": "import",
        }
        if role == "user":
            message["message_id"] = (
                str(item.get("dispatch_id") or "") or f"legacy:{digest}"
            )
        else:
            reply_id = str(item.get("reply_id") or "")
            message["reply_id"] = reply_id or f"legacy:{digest}"
            message["item_id"] = str(item.get("item_id") or "legacy")
            message["part_index"] = int(item.get("part_index") or 0)
        messages.append(message)
    return messages


def _import_file(client: MemoryClient, path: Path) -> int:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"跳过（读取失败）{path.name}：{exc}")
        return 0
    if not isinstance(data, dict):
        print(f"跳过（不是对象）{path.name}")
        return 0
    chat = data.get("chat")
    if not isinstance(chat, str) or not chat.strip():
        print(f"跳过（缺少 chat）{path.name}")
        return 0
    summary = data.get("summary")
    messages = _convert(chat, data)
    if not messages and not isinstance(summary, str):
        print(f"跳过（没有内容）{path.name}")
        return 0
    result = client.import_snapshot(
        chat,
        summary=summary if isinstance(summary, str) else "",
        messages=messages,
        title=chat,
    )
    return int(result.get("inserted") or 0)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="导入 LlmChat 旧记忆文件")
    parser.add_argument("--dir", required=True, help="旧记忆目录")
    parser.add_argument("--url", default="http://127.0.0.1:8102")
    parser.add_argument("--token", default="", help="admin token")
    parser.add_argument(
        "--dry-run", action="store_true", help="只统计，不写服务"
    )
    args = parser.parse_args(argv)

    directory = Path(args.dir)
    if not directory.is_dir():
        print(f"目录不存在：{directory}", file=sys.stderr)
        return 2

    files = sorted(
        path
        for path in directory.glob("*.json")
        if not path.name.endswith((".migrated", ".imported"))
    )
    if not files:
        print("没有需要导入的文件")
        return 0

    client = MemoryClient(
        HttpTransport(args.url, timeout=10.0), args.token
    )
    total = 0
    moved = 0
    try:
        for path in files:
            if args.dry_run:
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError) as exc:
                    print(f"跳过（读取失败）{path.name}：{exc}")
                    continue
                chat = data.get("chat") if isinstance(data, dict) else ""
                messages = _convert(chat or "", data) if chat else []
                print(f"{path.name} -> {chat!r} {len(messages)} 条")
                total += len(messages)
                continue
            try:
                inserted = _import_file(client, path)
            except ClientError as exc:
                print(f"导入失败 {path.name}：{exc}", file=sys.stderr)
                return 1
            total += inserted
            backup = path.with_name(f"{path.name}.migrated")
            try:
                path.replace(backup)
                moved += 1
            except OSError as exc:
                print(f"改名失败 {path.name}：{exc}", file=sys.stderr)
            print(f"导入 {path.name}：新增 {inserted} 条")
    finally:
        client.close()

    if args.dry_run:
        print(f"预演完成：共 {total} 条消息")
    else:
        print(f"完成：新增 {total} 条消息，重命名 {moved} 个文件")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
