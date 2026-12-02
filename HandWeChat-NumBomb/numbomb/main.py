# -*- coding: utf-8 -*-
"""应用入口：加载配置、初始化日志并连接网关。"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from handwechat_gateway_sdk.client import GatewayAuthError

from .app import NumBombApp, build_client
from .config import GameConfig
from .window import set_window_title
from . import __version__

LOGGER = logging.getLogger("numbomb.main")

BANNER = r"""
 _   _                 ____                  _
| \ | |_   _ _ __ ___ | __ )  ___  _ __ ___ | |__
|  \| | | | | '_ ` _ \|  _ \ / _ \| '_ ` _ \| '_ \
| |\  | |_| | | | | | | |_) | (_) | | | | | | |_) |
|_| \_|\__,_|_| |_| |_|____/ \___/|_| |_| |_|_.__/
     *  数字炸弹  *   微信群数字炸弹游戏机器人
"""


def print_banner(config: GameConfig, config_path: str) -> None:
    """启动时在控制台打印字符画 LOGO 与启动信息（不走日志格式）。"""
    log_file = config.log_file or "（未启用日志文件）"
    print(BANNER)
    print(f"  版本       : {__version__}")
    print(f"  app_id     : {config.app_id}")
    print(f"  网关地址   : {config.gateway_url}")
    print(f"  日志级别   : {config.log_level.upper()}")
    print(f"  日志文件   : {log_file}")
    print(f"  配置文件   : {config_path}")
    print("-" * 56)


def setup_logging(config: GameConfig) -> None:
    level = getattr(logging, config.log_level.upper(), logging.INFO)
    formatter = logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    root = logging.getLogger()
    root.setLevel(level)
    console = logging.StreamHandler()
    console.setFormatter(formatter)
    root.addHandler(console)
    if config.log_file:
        Path(config.log_file).parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            config.log_file,
            maxBytes=2 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        handler.setFormatter(formatter)
        root.addHandler(handler)


def parse_args(argv) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="微信群数字炸弹游戏机器人")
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
    setup_logging(config)
    print_banner(config, args.config)
    LOGGER.info("数字炸弹应用启动 app_id=%s url=%s", config.app_id, config.gateway_url)

    app = NumBombApp(config, client=None)
    client = build_client(config, app)
    app.client = client

    try:
        asyncio.run(client.run())
    except GatewayAuthError as exc:
        LOGGER.error("不可恢复错误：%s", exc)
        return 2
    except KeyboardInterrupt:
        LOGGER.info("收到退出信号，应用停止")
    return 0
