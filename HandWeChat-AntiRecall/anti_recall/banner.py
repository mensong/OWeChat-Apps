# -*- coding: utf-8 -*-
"""启动横幅输出。"""

from __future__ import annotations

from datetime import datetime

from .app import DEFAULT_URL

LOGO = r"""
    _    _   _ _____ ___    ____  _____ ____    _    _
   / \  | \ | |_   _|_ _|  |  _ \| ____/ ___|  / \  | |
  / _ \ |  \| | | |  | |   | |_) |  _|| |     / _ \ | |
 / ___ \| |\  | | |  | |   |  _ <| |__| |___ / ___ \| |___
/_/   \_\_| \_| |_| |___|  |_| \_\_____\____/_/   \_\_____|
"""

TITLE = "微信消息防撤回 · HandWeChat 网关应用"

RULE = "=" * 52


def print_banner(config: dict, started_at: datetime | None = None) -> None:
    started_at = started_at or datetime.now()
    url = config.get("url") or DEFAULT_URL
    log_path = config.get("log_path") or "（仅控制台）"

    print(LOGO)
    print(f"  {TITLE}")
    print(f"  {RULE}")
    print(f"  应用标识: {config.get('app_id', '')}")
    print(f"  网关地址: {url}")
    print(f"  日志文件: {log_path}")
    print("  消息规则: 全匹配（rules: []）")
    print(f"  启动时间: {started_at:%Y-%m-%d %H:%M:%S}")
    print(f"  {RULE}")
    print("  按 Ctrl+C 停止")
    print()
