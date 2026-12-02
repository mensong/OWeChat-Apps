"""服务入口：python -m handwechat_database --config config.json"""
from __future__ import annotations

import argparse
import logging
import platform
import sys
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

from . import __version__
from .config import ConfigError, ServiceConfig, load_config
from .server import build_server
from .service import DatabaseService
from .store import Store
from .window import set_window_title

log = logging.getLogger("handwechat_database")


def setup_logging(log_dir: Path) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(log_dir / "database.log",
                                  maxBytes=10 * 1024 * 1024, backupCount=5,
                                  encoding="utf-8")
    handler.setFormatter(logging.Formatter(
        "%(asctime)s | %(levelname)s | %(message)s"))
    console = logging.StreamHandler()
    console.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    log.setLevel(logging.INFO)
    log.addHandler(handler)
    log.addHandler(console)


def startup_info(cfg: ServiceConfig) -> list[tuple[str, str]]:
    apps = "、".join(f"{a.id}({','.join(sorted(a.scopes))})" for a in cfg.apps)
    return [
        ("版本", __version__),
        ("监听", f"{cfg.host}:{cfg.port}"),
        ("数据库", cfg.db_path),
        ("日志", str(Path(cfg.log_dir) / "database.log")),
        ("应用", apps),
        ("运行环境", f"Python {platform.python_version()} · "
                     f"{platform.system()} {platform.release()}"),
        ("启动时间", datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")),
    ]


def print_info(rows: list[tuple[str, str]]) -> None:
    width = max(len(k) for k, _ in rows)
    for key, value in rows:
        print(f"  {key.ljust(width)} : {value}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="HandWeChat 基础数据服务")
    parser.add_argument("--config", default="config.json")
    args = parser.parse_args(argv)

    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        print(f"配置加载失败：{exc}", file=sys.stderr)
        return 1

    set_window_title("Database")
    setup_logging(Path(cfg.log_dir))
    print(f"HandWeChat Database {__version__}")
    print_info(startup_info(cfg))

    store = Store(cfg.db_path, busy_timeout_ms=cfg.busy_timeout_ms,
                  settings=cfg.settings)
    service = DatabaseService(store, cfg.apps,
                              tx_idle_seconds=cfg.tx_idle_seconds)
    server = build_server(cfg.host, cfg.port, service)
    log.info("database service listening on %s:%d db=%s",
             cfg.host, cfg.port, cfg.db_path)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log.info("interrupted, exiting")
    finally:
        server.shutdown()
        server.server_close()
        service.close()
        log.info("database service stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
