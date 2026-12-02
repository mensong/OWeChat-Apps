# -*- coding: utf-8 -*-
"""启动微信群大富翁应用。"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from pathlib import Path

from handwechat_gateway_sdk import GatewayClient
from handwechat_gateway_sdk.client import GatewayAuthError

from .banner import StartupBanner
from .config import AppConfig
from .session import MonopolySession
from .store import StateStore
from .window import set_window_title

LOG = logging.getLogger("monopoly")


def setup_logging(config: AppConfig, level: str = "INFO") -> None:
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    for handler in list(root.handlers):
        root.removeHandler(handler)
    formatter = logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s: %(message)s"
    )

    console = logging.StreamHandler()
    console.setLevel(getattr(logging, level.upper(), logging.INFO))
    console.setFormatter(formatter)
    root.addHandler(console)

    if config.log_file:
        log_path = Path(config.log_file)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(log_path, encoding="utf-8")
        file_handler.setLevel(logging.DEBUG)
        file_handler.setFormatter(formatter)
        root.addHandler(file_handler)


def build_client(
    config: AppConfig, session: MonopolySession, banner: StartupBanner | None = None
) -> GatewayClient:
    def on_connected(pin) -> None:
        session.on_connected(pin)
        if banner is not None:
            context = getattr(session.client, "context", None)
            banner.connected(session.current_chat(), getattr(context, "online", None))

    client = GatewayClient(
        app_id=config.app_id,
        token=config.token,
        url=config.gateway_url,
        rules=[
            {"keywords": ["大富翁"]},
            {"regex": r"大\s*富\s*翁"},
            {"regex": r"^\s*(加|摇|买|过|完|保|卡|看|产|帮)\s*[。，！？.!?]*\s*$"},
            {"regex": r"^\s*(建|押|赎|契)\s*\S*\s*[。，！？.!?]*\s*$"},
        ],
        on_offer=session.on_offer,
        on_connected=on_connected,
        on_pin_expired=session.on_pin_expired,
        on_send_result=session.on_send_result,
        on_chat_changed=session.on_chat_changed,
        reconnect_seconds=config.reconnect_seconds,
    )
    session.attach(client)
    return client


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="微信群大富翁")
    parser.add_argument("--config", default="config.json", help="配置文件路径")
    parser.add_argument("--url", default="", help="覆盖网关 WebSocket 地址")
    parser.add_argument("--app-id", default="", help="覆盖 app_id")
    parser.add_argument("--token", default="", help="覆盖 token")
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
    )
    parser.add_argument("--no-banner", action="store_true", help="不打印启动横幅")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    config_path = Path(args.config)
    if config_path.exists():
        config = AppConfig.load(config_path)
    else:
        config = AppConfig()
        print(
            f"未找到 {config_path}，使用默认配置（app_id={config.app_id}）",
            file=sys.stderr,
        )
    if args.url:
        config.gateway_url = args.url
    if args.app_id:
        config.app_id = args.app_id
    if args.token:
        config.token = args.token

    set_window_title(config.app_id)
    setup_logging(config, args.log_level)
    banner = None
    if not args.no_banner and sys.stdout.isatty():
        banner = StartupBanner(sys.stdout, config, str(config_path))
        banner.show()
    LOG.debug("连接网关：%s（app_id=%s）", config.gateway_url, config.app_id)

    store = StateStore(config.state_file, logger=logging.getLogger("monopoly.store"))
    session = MonopolySession(config, store)
    client = build_client(config, session, banner)

    try:
        asyncio.run(client.run())
    except KeyboardInterrupt:
        LOG.info("已停止")
    except GatewayAuthError as exc:
        LOG.error("网关拒绝连接：%s", exc)
        return 1
    finally:
        session.close()
    return 0


if __name__ == "__main__":
    os.chdir(Path(__file__).resolve().parent.parent)
    raise SystemExit(main())
