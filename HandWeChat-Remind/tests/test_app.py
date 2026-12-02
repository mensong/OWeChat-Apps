# -*- coding: utf-8 -*-
"""应用装配与入口测试。"""

import asyncio
import json
import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from handwechat_gateway_sdk import ChatInfo, GatewayContext, SendResult
from handwechat_gateway_sdk.client import GatewayAuthError, PinInfo

import main as main_module
from reminder import app as app_module
from reminder.app import ReminderApp
from reminder.rules import build_rules


@pytest.fixture(autouse=True)
def clean_root_logging() -> Iterator[None]:
    root = logging.getLogger()
    before = list(root.handlers)
    yield
    for handler in list(root.handlers):
        if handler not in before:
            root.removeHandler(handler)
            handler.close()


def make_config(tmp_path: Path) -> dict[str, Any]:
    return {
        "bot_name": "机器人名字",
        "app_id": "reminder",
        "token": "reminder-token",
        "gateway_url": "ws://127.0.0.1:1/ws",
        "store_path": str(tmp_path / "reminders.json"),
        "log_path": str(tmp_path / "logs" / "reminder.log"),
        "log_level": "INFO",
    }


def test_app_builds_store_and_handler(tmp_path: Path) -> None:
    app = ReminderApp(make_config(tmp_path))
    assert app.store.snapshot() == []
    assert app.handler.store is app.store


def test_callbacks_do_not_raise(tmp_path: Path) -> None:
    app = ReminderApp(make_config(tmp_path))
    app._on_connected(PinInfo(app_id="reminder"))
    app._on_connected(None)
    app._on_send_result(
        SendResult(request_id="r1", status="success", final=True, ok=True)
    )
    app._on_send_result(
        SendResult(request_id="r2", status="failed", final=True, ok=False, error="x")
    )
    app._on_chat_changed(ChatInfo(chat_title="群聊A", chat_type="group"))
    app._on_upstream_state(GatewayContext(online=True, chat_title="群聊A"))


def test_current_chat_strips_group_count(tmp_path: Path) -> None:
    app = ReminderApp(make_config(tmp_path))

    class FakeClient:
        context = GatewayContext(
            online=True, chat_title="888种田大队  （71）", chat_type="group"
        )

    app.client = FakeClient()  # type: ignore[assignment]
    assert app._current_chat() == ("888种田大队", "group")


class FakeGatewayClient:
    instances: list["FakeGatewayClient"] = []

    def __init__(
        self,
        app_id: str,
        *,
        token: str = "",
        url: str = "",
        rules: object = None,
        on_offer: object = None,
        on_connected: object = None,
        on_send_result: object = None,
        on_chat_changed: object = None,
        on_upstream_state: object = None,
    ) -> None:
        self.app_id = app_id
        self.token = token
        self.url = url
        self.rules = rules
        self.connected = False
        FakeGatewayClient.instances.append(self)

    async def run(self) -> None:
        return

    async def send(self, text: str, request_id: str = "", dispatch_id: str = "") -> None:
        return


class FakeWebServer:
    instances: list["FakeWebServer"] = []

    def __init__(
        self,
        store: object,
        *,
        host: str = "",
        port: int = 0,
        min_cron_interval_minutes: int = 15,
    ) -> None:
        self.store = store
        self.host = host
        self.port = port
        self.min_cron_interval_minutes = min_cron_interval_minutes
        self.started = False
        self.stopped = False
        FakeWebServer.instances.append(self)

    def start(self) -> None:
        self.started = True

    def stop(self) -> None:
        self.stopped = True


def test_run_wires_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    FakeGatewayClient.instances.clear()
    FakeWebServer.instances.clear()
    monkeypatch.setattr(app_module, "GatewayClient", FakeGatewayClient)
    monkeypatch.setattr(app_module, "WebServer", FakeWebServer)
    config = make_config(tmp_path)
    app = ReminderApp(config)

    asyncio.run(app.run())

    client = FakeGatewayClient.instances[0]
    assert client.app_id == "reminder"
    assert client.token == "reminder-token"
    assert client.url == config["gateway_url"]
    assert client.rules == build_rules("机器人名字")
    assert app.rules_source == "auto"
    assert app.scheduler is not None

    web = FakeWebServer.instances[0]
    assert web.started is True
    assert web.stopped is True


@pytest.mark.parametrize("rules", [[{"keywords": ["提醒我"]}], []])
def test_run_passes_configured_rules(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, rules: list[dict]
) -> None:
    FakeGatewayClient.instances.clear()
    FakeWebServer.instances.clear()
    monkeypatch.setattr(app_module, "GatewayClient", FakeGatewayClient)
    monkeypatch.setattr(app_module, "WebServer", FakeWebServer)
    config = make_config(tmp_path)
    config["rules"] = rules
    app = ReminderApp(config)

    asyncio.run(app.run())

    assert app.rules_source == "config"
    assert FakeGatewayClient.instances[0].rules == rules


def test_load_config_resolves_relative_paths(tmp_path: Path) -> None:
    config_path = tmp_path / "config.json"
    config_path.write_text(
        json.dumps({"bot_name": "机器人名字", "app_id": "reminder", "token": "t"}),
        encoding="utf-8",
    )
    config = main_module.load_config(config_path)
    assert config["store_path"] == str(tmp_path / "data" / "reminders.json")
    assert config["log_path"] == str(tmp_path / "data" / "logs" / "reminder.log")


def test_setup_logging_creates_file(tmp_path: Path) -> None:
    log_path = tmp_path / "logs" / "reminder.log"
    main_module.setup_logging(log_path, "INFO")
    logging.getLogger("reminder.test").info("hello")
    assert log_path.exists()
    assert "hello" in log_path.read_text(encoding="utf-8")


def test_print_banner_shows_startup_info(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    config = make_config(tmp_path)

    main_module.print_banner(config)

    out = capsys.readouterr().out
    assert "定时提醒" in out
    assert "应用编号：reminder" in out
    assert "机器人名：机器人名字" in out
    assert "网关地址：ws://127.0.0.1:1/ws" in out
    assert "管理界面：http://0.0.0.0:8200" in out
    assert "数据文件：" + config["store_path"] in out
    assert "Python " in out


def test_main_returns_1_on_auth_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps(make_config(tmp_path)), encoding="utf-8")

    class AuthFailApp:
        def __init__(self, config: dict[str, Any]) -> None:
            self.config = config

        async def run(self) -> None:
            raise GatewayAuthError("token 不匹配")

    monkeypatch.setattr(main_module, "ReminderApp", AuthFailApp)
    monkeypatch.setattr(main_module, "setup_logging", lambda *args, **kwargs: None)
    assert main_module.main([str(config_path)]) == 1


def test_main_returns_0_on_clean_exit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps(make_config(tmp_path)), encoding="utf-8")

    class IdleApp:
        def __init__(self, config: dict[str, Any]) -> None:
            self.config = config

        async def run(self) -> None:
            return

    monkeypatch.setattr(main_module, "ReminderApp", IdleApp)
    monkeypatch.setattr(main_module, "setup_logging", lambda *args, **kwargs: None)
    assert main_module.main([str(config_path)]) == 0
