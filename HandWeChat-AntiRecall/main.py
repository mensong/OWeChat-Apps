# -*- coding: utf-8 -*-
"""防撤回应用启动入口。"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from pathlib import Path

from handwechat_gateway_sdk.client import GatewayAuthError

from anti_recall.app import build_client
from anti_recall.banner import print_banner
from anti_recall.window import set_window_title

CONFIG_PATH = Path(__file__).with_name("config.json")

log = logging.getLogger(__name__)


def load_config(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def setup_logging(config: dict) -> None:
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    formatter = logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s %(message)s"
    )

    stream = logging.StreamHandler()
    stream.setFormatter(formatter)
    root.addHandler(stream)

    log_path = config.get("log_path")
    if log_path:
        file_path = Path(log_path)
        if not file_path.parent.exists():
            file_path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(file_path, encoding="utf-8")
        file_handler.setFormatter(formatter)
        root.addHandler(file_handler)


async def run(config: dict) -> None:
    client = build_client(config)
    await client.run()


def main() -> None:
    config = load_config(CONFIG_PATH)
    set_window_title(config["app_id"])
    print_banner(config)
    setup_logging(config)
    try:
        asyncio.run(run(config))
    except GatewayAuthError as exc:
        log.error("网关拒绝连接：%s", exc)
        sys.exit(1)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
