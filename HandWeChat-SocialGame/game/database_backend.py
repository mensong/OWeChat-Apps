"""数据服务后端选择：生产走 HTTP，模拟器/测试走进程内服务。"""
from __future__ import annotations

import importlib
import importlib.util
import logging
import os
import sys
from pathlib import Path

from .store_client import StoreClient

log = logging.getLogger("game")


def _ensure_service_package() -> None:
    """让 WeChatBot 在本地开发时能直接导入同级 HandWeChat-Database。"""
    if importlib.util.find_spec("handwechat_database") is not None:
        return
    here = Path(__file__).resolve()
    candidates = []
    env_home = os.environ.get("HANDWECHAT_DATABASE_HOME")
    if env_home:
        candidates.append(Path(env_home))
    candidates += [
        here.parents[2] / "HandWeChat-Database",
        here.parents[1] / "HandWeChat-Database",
    ]
    for path in candidates:
        if (path / "handwechat_database" / "__init__.py").exists():
            sys.path.insert(0, str(path))
            importlib.import_module("handwechat_database")
            return
    raise ImportError(
        "找不到 handwechat_database 包；请安装 HandWeChat-Database 或把 "
        "HANDWECHAT_DATABASE_HOME 指向其目录")


def build_http_store(url: str, token: str) -> StoreClient:
    return StoreClient(base_url=url, token=token)


def build_embedded_store(db_path: str, cfg=None,
                         token: str = "wechatbot-local") -> StoreClient:
    _ensure_service_package()
    from handwechat_database.client import LocalTransport
    from handwechat_database.config import AppAccount
    from handwechat_database.service import DatabaseService
    from handwechat_database.store import Store as SqliteStore

    settings = None
    if cfg is not None:
        settings = {
            "initial_coins": cfg.get("initial_coins"),
            "charm_base": cfg.get("charm_base"),
            "charm_decay_period_days": cfg.get("charm_decay_period_days"),
            "charm_decay_rate": cfg.get("charm_decay_rate"),
        }
    store = SqliteStore(db_path, settings=settings)
    service = DatabaseService(
        store,
        [AppAccount("wechatbot-local", token,
                    frozenset({"game", "economy", "admin"}))],
        tx_idle_seconds=60,
    )
    return StoreClient(transport=LocalTransport(service), token=token,
                       debug_store=store, owned_service=service)


def build_store_from_config(cfg) -> StoreClient:
    url = cfg.get("database_url")
    if not url:
        raise RuntimeError(
            "database_url 未配置；WeChatBot 本地嵌入式模式已停用，请先启动 "
            "HandWeChat-Database 并配置 database_url / database_token")
    if not cfg.get("database_token"):
        log.warning("database_token 为空，数据服务会拒绝请求；请与 "
                    "HandWeChat-Database/config.json 的 apps[].token 保持一致")
    return build_http_store(url, cfg.get("database_token"))
