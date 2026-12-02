# -*- coding: utf-8 -*-
"""定时提醒应用入口：加载配置、初始化日志、启动事件循环。"""

from __future__ import annotations

import asyncio
import json
import logging
import platform
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from handwechat_gateway_sdk.client import GatewayAuthError

from reminder.app import ReminderApp
from reminder.window import set_window_title

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"
DEFAULT_CONFIG = Path(__file__).with_name("config.json")

# 纯 ASCII，避免 Windows GBK 控制台打印框线/块字符时乱码
LOGO = r"""
  ____  _____ __  __ ___ _   _ ____
 |  _ \| ____|  \/  |_ _| \ | |  _ \
 | |_) |  _| | |\/| || ||  \| | | | |
 |  _ <| |___| |  | || || |\  | |_| |
 |_| \_\_____|_|  |_|___|_| \_|____/
"""


def print_banner(config: dict) -> None:
    web_host = str(config.get("web_host", "0.0.0.0"))
    web_port = int(config.get("web_port", 8200))
    lines = [
        LOGO.rstrip("\n"),
        "",
        "  定时提醒 · HandWeChat 网关应用",
        "  " + "-" * 44,
        f"  应用编号：{config.get('app_id', '')}",
        f"  机器人名：{config.get('bot_name', '')}",
        f"  网关地址：{config.get('gateway_url', '')}",
        f"  管理界面：http://{web_host}:{web_port}",
        f"  数据文件：{config.get('store_path', '')}",
        f"  日志文件：{config.get('log_path', '')}",
        f"  运行环境：Python {platform.python_version()}",
        "  " + "-" * 44,
    ]
    print("\n".join(lines))


def setup_logging(log_path: Path, level: str) -> None:
    formatter = logging.Formatter(LOG_FORMAT)
    root = logging.getLogger()
    root.setLevel(level.upper())
    stream = logging.StreamHandler()
    stream.setFormatter(formatter)
    root.addHandler(stream)

    log_path.parent.mkdir(parents=True, exist_ok=True)
    file_handler = RotatingFileHandler(
        log_path, maxBytes=10 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)


def load_config(path: Path) -> dict:
    with open(path, encoding="utf-8") as fh:
        config = json.load(fh)
    base = path.parent
    config["store_path"] = str(base / config.get("store_path", "data/reminders.json"))
    config["log_path"] = str(base / config.get("log_path", "data/logs/reminder.log"))
    return config


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    config_path = Path(args[0]) if args else DEFAULT_CONFIG
    config = load_config(config_path)
    set_window_title(config["app_id"])
    setup_logging(Path(config["log_path"]), str(config.get("log_level", "INFO")))
    print_banner(config)
    log = logging.getLogger("reminder.main")
    log.info(
        "启动提醒应用 app_id=%s gateway=%s bot=%s",
        config.get("app_id"),
        config.get("gateway_url"),
        config.get("bot_name"),
    )
    try:
        asyncio.run(ReminderApp(config).run())
    except GatewayAuthError as exc:
        log.error("网关拒绝连接：%s", exc)
        return 1
    except KeyboardInterrupt:
        log.info("收到中断，退出")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
