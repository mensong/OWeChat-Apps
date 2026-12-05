"""入口：python -m stock_game --config config.json"""
from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from logging.handlers import RotatingFileHandler

from handwechat_gateway_sdk import GatewayClient
from handwechat_gateway_sdk.client import GatewayAuthError

from . import __version__
from .banner import StartupBanner
from .config import AppConfig, ConfigError
from .db_client import DbClient
from .market import MarketEngine
from .session import StockSession
from .universe import Universe, UniverseError
from .window import set_window_title

LOG = logging.getLogger("stock_game")


def setup_logging(config: AppConfig) -> None:
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    for handler in list(root.handlers):
        root.removeHandler(handler)
    formatter = logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s: %(message)s")

    console = logging.StreamHandler()
    console.setLevel(getattr(logging, config.log_level.upper(), logging.INFO))
    console.setFormatter(formatter)
    root.addHandler(console)

    path = config.resolved_log_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    file_handler = RotatingFileHandler(
        path, maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8")
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)


def build_client(config: AppConfig, session: StockSession,
                 banner: StartupBanner | None = None) -> GatewayClient:
    def on_connected(pin) -> None:
        session.on_connected(pin)
        if banner is not None:
            context = getattr(session.client, "context", None)
            banner.connected(session.current_chat(),
                             getattr(context, "online", None))

    client = GatewayClient(
        app_id=config.app_id,
        token=config.app_token_value(),
        url=config.gateway_url,
        rules=config.rules_value(),
        on_offer=session.on_offer,
        on_connected=on_connected,
        on_chat_changed=session.on_chat_changed,
        on_send_result=session.on_send_result,
        reconnect_seconds=config.reconnect_seconds,
    )
    session.attach(client)
    return client


async def market_loop(session: StockSession, interval: float) -> None:
    while True:
        await asyncio.sleep(interval)
        try:
            session.run_tick()
        except Exception:
            LOG.exception("行情 tick 失败")


async def settle_loop(session: StockSession, interval: float) -> None:
    await asyncio.sleep(min(5.0, interval))
    while True:
        try:
            await session.settle_companies()
        except Exception:
            LOG.exception("公司结算循环失败")
        await asyncio.sleep(interval)


async def save_loop(session: StockSession, path, interval: float) -> None:
    while True:
        await asyncio.sleep(interval)
        try:
            await session.sync_company_prices()
        except Exception:
            LOG.exception("公司价格同步失败")
        try:
            await asyncio.to_thread(session.market.save_state, path)
        except Exception:
            LOG.exception("行情快照保存失败")


async def run(config: AppConfig, session: StockSession,
              client: GatewayClient) -> None:
    state_path = config.resolved_market_state_path()
    background = [
        asyncio.create_task(
            market_loop(session, config.tick_seconds), name="market-tick"),
        asyncio.create_task(
            settle_loop(session, config.settle_interval_seconds),
            name="company-settle"),
        asyncio.create_task(
            save_loop(session, state_path,
                      config.market_save_interval_seconds),
            name="market-save"),
    ]
    try:
        await client.run()
    finally:
        for task in background:
            task.cancel()
        await asyncio.gather(*background, return_exceptions=True)
        try:
            session.market.save_state(state_path)
        except OSError:
            LOG.exception("退出时保存行情快照失败")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="微信群模拟炒股与虚拟公司")
    parser.add_argument("--config", default="config.json", help="配置文件路径")
    parser.add_argument("--url", default="", help="覆盖网关 WebSocket 地址")
    parser.add_argument("--log-level", default="",
                        help="覆盖日志级别")
    parser.add_argument("--no-banner", action="store_true",
                        help="不打印启动横幅")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        config = AppConfig.load(args.config)
    except ConfigError as exc:
        print(f"配置加载失败：{exc}", file=sys.stderr)
        return 1
    if args.url:
        config.gateway_url = args.url
    if args.log_level:
        config.log_level = args.log_level
    set_window_title(config.app_id)
    setup_logging(config)

    try:
        universe = Universe.load(config.resolved_universe_path())
    except UniverseError as exc:
        LOG.error("股票池加载失败：%s", exc)
        return 1

    banner = None
    if not args.no_banner and sys.stdout.isatty():
        banner = StartupBanner(sys.stdout, config, str(args.config),
                               len(universe.stocks))
        banner.show()

    LOG.info("Stock Game %s 启动：app_id=%s gateway=%s database=%s 股票=%d",
             __version__, config.app_id, config.gateway_url,
             config.database_url, len(universe.stocks))
    if not config.app_token_value():
        LOG.warning("未配置网关 token（环境变量 %s），网关可能拒绝连接",
                    config.app_token_env)
    if not config.database_token_value():
        LOG.warning("未配置数据库 token（环境变量 %s）",
                    config.database_token_env)

    db = DbClient(config.database_url, config.database_token_value(),
                  config.database_timeout_seconds)
    market = MarketEngine(universe)
    state_path = config.resolved_market_state_path()
    try:
        if market.load_state(state_path):
            LOG.info("已加载行情快照：%s", state_path)
        else:
            LOG.info("未找到行情快照，使用初始行情：%s", state_path)
    except (OSError, ValueError) as exc:
        LOG.warning("行情快照加载失败，使用初始行情：%s", exc)
    session = StockSession(config, universe, db, market)
    client = build_client(config, session, banner)

    try:
        asyncio.run(run(config, session, client))
    except KeyboardInterrupt:
        LOG.info("已停止")
    except GatewayAuthError as exc:
        LOG.error("网关拒绝连接：%s", exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
