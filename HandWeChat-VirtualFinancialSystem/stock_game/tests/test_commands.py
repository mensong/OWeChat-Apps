"""指令解析表驱动测试。"""
from __future__ import annotations

import re

import pytest

from stock_game.commands import parse_command
from stock_game.config import DEFAULT_RULES

GATEWAY_RULES = [re.compile(item["regex"])
                 for item in DEFAULT_RULES if item.get("regex")]


@pytest.mark.parametrize("text,kind,arg,qty", [
    ("股票帮助", "help", "", 0),
    ("炒股帮助", "help", "", 0),
    ("金融帮助", "help", "", 0),
    ("持仓", "portfolio", "", 0),
    ("我的资产", "assets", "", 0),
    ("账户", "assets", "", 0),
    ("行情", "quote", "", 0),
    ("行情 F001", "quote", "F001", 0),
    ("行情F001", "quote", "F001", 0),
    ("行情 云岭白酒", "quote", "云岭白酒", 0),
    ("买入 F001 10", "buy", "F001", 10),
    ("买入F001 10", "buy", "F001", 10),
    ("买入F001-100", "buy", "F001", 100),
    ("买入 F001-100", "buy", "F001", 100),
    ("买入F00110", "buy", "F00110", 0),
    ("买 云岭 5", "buy", "云岭", 5),
    ("买入云岭-100", "buy", "云岭", 100),
    ("买入云岭10", "buy", "云岭10", 0),
    ("卖出 C001 20", "sell", "C001", 20),
    ("卖出C001 20", "sell", "C001", 20),
    ("卖出C001-5", "sell", "C001", 5),
    ("清仓", "clear_positions", "", 0),
    ("一键卖出", "clear_positions", "", 0),
    ("全部卖出", "clear_positions", "", 0),
    ("卖出C00120", "sell", "C00120", 0),
    ("卖 f001 1", "sell", "f001", 1),
    ("注册公司 云岭奶茶", "register_company", "云岭奶茶", 0),
    ("创建公司云岭奶茶", "register_company", "云岭奶茶", 0),
    ("注册公司 云岭奶茶 1000", "register_company", "云岭奶茶", 0),
    ("注册公司云岭奶茶1000", "register_company", "云岭奶茶1000", 0),
    ("我的 持仓", "portfolio", "", 0),
    ("股 票 帮 助", "help", "", 0),
    ("公司列表", "companies", "", 0),
    ("我的公司", "my_company", "", 0),
    ("公司详情 C001", "company_detail", "C001", 0),
    ("公司详情", "company_detail", "", 0),
])
def test_valid_commands(text, kind, arg, qty):
    command = parse_command(text)
    assert command.kind == kind
    assert command.arg == arg
    assert command.qty == qty


@pytest.mark.parametrize("text", [
    "", "   ", "今天天气不错", "开户", "股票", "重置炒股",
    "开始炒股", "模拟炒股", "重置炒股 确认", "重置炒股 confirm",
    "退出炒股", "结束炒股", "退出模拟炒股",
    "买入", "卖出", "注册公司",
    "排行", "排行5", "排行榜 5", "股票排行10",
])
def test_invalid_or_foreign(text):
    assert parse_command(text).kind == ""


def test_buy_qty_is_integer():
    assert parse_command("买入 F001 123").qty == 123
    assert parse_command("买入 F001 １２３").qty == 123


def test_register_company_capital():
    assert parse_command("注册公司 云岭奶茶").amount == 0
    assert parse_command("注册公司 云岭奶茶 1000").amount == 1000
    assert parse_command("创建公司 云岭 10000").amount == 10000
    assert parse_command("注册公司 公司2026").arg == "公司2026"
    assert parse_command("注册公司 公司2026").amount == 0


@pytest.mark.parametrize("text", [
    "股票帮助", "炒股帮助", "金融帮助",
    "行情", "行情 F001", "行情F001", "报价 云岭", "报价云岭",
    "买入 F001 10", "买入F001 10", "买入F00110", "买入F001-100",
    "卖出 C001 5", "卖出C001 5", "卖出C0015", "卖出C001-5",
    "清仓", "一键卖出", "全部卖出",
    "持仓", "资产", "账户",
    "注册公司 云岭奶茶", "注册公司云岭奶茶",
    "注册公司 云岭奶茶 1000", "注册公司云岭奶茶1000",
    "公司列表", "我的公司", "公司详情 C001", "公司详情C001", "公司详情",
])
def test_gateway_rules_cover_command(text):
    assert any(rule.match(text) for rule in GATEWAY_RULES), text
