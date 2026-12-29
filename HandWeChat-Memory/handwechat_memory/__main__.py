# -*- coding: utf-8 -*-
"""命令行入口：启动记忆服务。"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path
import sys
import threading

from .banner import StartupBanner
from .compressor import Compressor, start_compressor
from .config import ConfigError, MemoryConfig, load_config
from .llm import Summarizer
from .server import build_server
from .service import MemoryService
from .store import MemoryStore
from .window import set_window_title

WINDOW_TITLE = "HandWeChat-Memory"


def _setup_logging(config: MemoryConfig) -> logging.Logger:
    config.log_dir.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    root.setLevel(getattr(logging, config.level, logging.INFO))
    for handler in list(root.handlers):
        root.removeHandler(handler)
    formatter = logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    file_handler = logging.FileHandler(
        config.log_dir / config.log_file, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)
    root.addHandler(file_handler)
    root.addHandler(stream_handler)
    return logging.getLogger("handwechat_memory")


def _cmd_serve(
    config: MemoryConfig, config_path: str, *, show_banner: bool = True
) -> int:
    banner = None
    if show_banner and sys.stdout.isatty():
        banner = StartupBanner(sys.stdout, config, config_path)
        banner.show()
    logger = _setup_logging(config)
    logger.info(
        "启动记忆服务 %s:%d db=%s",
        config.host,
        config.port,
        config.db_path,
    )
    logger.info(
        "压缩 enabled=%s max=%d keep=%d batch=%d quiet=%.0fs tick=%.0fs "
        "hard=%d chars=%d",
        config.compression.enabled,
        config.compression.max_messages,
        config.compression.keep_recent,
        config.compression.compress_batch,
        config.compression.quiet_seconds,
        config.compression.tick_seconds,
        config.compression.hard_max_messages,
        config.compression.max_context_chars,
    )
    if config.compression.enabled:
        logger.info(
            "摘要模型 endpoint=%s model=%s key=%s",
            config.llm.endpoint,
            config.llm.model,
            "已配置" if config.llm.api_key else "未配置",
        )
    if not config.apps:
        logger.warning("apps 为空：服务不校验 token，仅建议用于本机调试")

    store = MemoryStore(config.db_path)
    compressor = None
    stop_event = None
    compressor_thread = None
    if config.compression.enabled:
        summarizer = Summarizer(config.llm, logger)
        compressor = Compressor(
            store, config.compression, summarizer, logger=logger
        )
        compressor_thread, stop_event = start_compressor(
            compressor, logger
        )

    service = MemoryService(
        store,
        config.apps,
        compressor=compressor,
        compression_enabled=bool(config.compression.enabled),
    )
    server = build_server(config.host, config.port, service)
    counts = store.counts()
    logger.info(
        "就绪 chats=%d messages=%d", counts["chats"], counts["messages"]
    )
    if banner is not None:
        banner.ready(f"http://{config.host}:{config.port}")
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        logger.info("收到停止信号")
    finally:
        server.server_close()
        if stop_event is not None:
            stop_event.set()
        if compressor_thread is not None:
            compressor_thread.join(timeout=5)
        store.close()
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, OSError):
            pass

    parser = argparse.ArgumentParser(
        prog="handwechat_memory",
        description="HandWeChat 共享聊天记忆服务",
    )
    parser.add_argument(
        "--config", default="config.json", help="配置文件路径"
    )
    parser.add_argument("--no-banner", action="store_true", help="不打印启动横幅")
    args = parser.parse_args(argv)
    try:
        config = load_config(args.config)
    except ConfigError as exc:
        print(f"配置错误：{exc}", file=sys.stderr)
        return 2
    set_window_title(WINDOW_TITLE)
    return _cmd_serve(config, args.config, show_banner=not args.no_banner)


if __name__ == "__main__":
    raise SystemExit(main())
