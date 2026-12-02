# -*- coding: utf-8 -*-
"""命令行入口：python -m handwechat_llm --config config.json"""

from __future__ import annotations

import argparse
import asyncio
import sys

from handwechat_gateway_sdk.client import GatewayAuthError

from .app import LLMApp
from .banner import print_banner
from .config import ConfigError, load_config
from .logging_setup import setup_logging
from .window import set_window_title


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="把微信群里的 @机器人 消息接入大模型"
    )
    parser.add_argument(
        "--config",
        default="config.json",
        help="配置文件路径，默认 config.json",
    )
    args = parser.parse_args(argv)

    try:
        config = load_config(args.config)
    except ConfigError as exc:
        print(f"配置错误：{exc}", file=sys.stderr)
        return 2

    set_window_title(config.gateway.app_id)
    logger = setup_logging(config.logging)
    print_banner(config)
    app = LLMApp(config)

    try:
        asyncio.run(app.run())
    except GatewayAuthError as exc:
        logger.error(
            "网关拒绝连接：%s；请检查 app_id、token、protocol 和 enabled", exc
        )
        return 2
    except KeyboardInterrupt:
        logger.info("收到中断，退出")
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
