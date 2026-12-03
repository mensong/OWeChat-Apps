# -*- coding: utf-8 -*-
"""应用入口：加载配置、初始化日志并连接网关。"""

from __future__ import annotations

import argparse
import asyncio
import logging
import queue
import sys
from logging.handlers import QueueHandler, QueueListener, RotatingFileHandler
from pathlib import Path

from handwechat_gateway_sdk.client import GatewayAuthError

from . import __version__
from .app import DiceApp, build_client
from .config import GameConfig
from .window import set_window_title

LOGGER = logging.getLogger("disbo.main")

BANNER = r"""
 ____  _          ____
|  _ \(_) ___ ___| __ )  ___
| | | | |/ __/ _ \  _ \ / _ \
| |_| | | (_|  __/ |_) | (_) |
|____/|_|\___\___|____/ \___/
     *  骰子猜大小  *   微信群金币投注游戏
"""


def print_banner(config: GameConfig, config_path: str) -> None:
    print(BANNER)
    print(f"  版本       : {__version__}")
    print(f"  app_id     : {config.app_id}")
    print(f"  网关地址   : {config.gateway_url}")
    print(f"  数据服务   : {config.database_url}")
    print(f"  日志级别   : {config.log_level.upper()}")
    print(f"  日志文件   : {config.log_file or '（未启用日志文件）'}")
    print(f"  配置文件   : {config_path}")
    print("-" * 56)
    sys.stdout.flush()


def setup_logging(config: GameConfig) -> QueueListener:
    level = getattr(logging, config.log_level.upper(), logging.INFO)
    formatter = logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    handlers = []
    console = logging.StreamHandler()
    console.setFormatter(formatter)
    handlers.append(console)
    if config.log_file:
        Path(config.log_file).parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            config.log_file,
            maxBytes=2 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        handler.setFormatter(formatter)
        handlers.append(handler)

    # 日志 I/O 放到独立线程：控制台被选中/窗口拖动或磁盘抖动时，
    # 同步写日志会卡住事件循环，进而拖慢下注和开奖。
    record_queue: queue.Queue = queue.Queue(-1)
    listener = QueueListener(
        record_queue, *handlers, respect_handler_level=True
    )
    listener.start()
    root = logging.getLogger()
    root.setLevel(level)
    root.addHandler(QueueHandler(record_queue))
    return listener


def parse_args(argv) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="微信群骰子猜大小游戏机器人")
    parser.add_argument(
        "--config",
        default="config.json",
        help="配置文件路径（默认 config.json）",
    )
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    config = GameConfig.load(args.config)
    set_window_title(config.app_id)
    listener = setup_logging(config)
    try:
        print_banner(config, args.config)
        LOGGER.info(
            "骰子猜大小启动 app_id=%s gateway=%s database=%s",
            config.app_id,
            config.gateway_url,
            config.database_url,
        )

        app = DiceApp(config)
        client = build_client(config, app)
        app.client = client

        async def run_client() -> None:
            try:
                await client.run()
            finally:
                await app.engine.shutdown()

        try:
            asyncio.run(run_client())
        except GatewayAuthError as exc:
            LOGGER.error("不可恢复错误：%s", exc)
            return 2
        except KeyboardInterrupt:
            LOGGER.info("收到退出信号，应用停止")
        return 0
    finally:
        listener.stop()
