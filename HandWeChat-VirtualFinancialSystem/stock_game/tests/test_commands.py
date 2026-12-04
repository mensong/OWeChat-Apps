"""指令解析表驱动测试。"""
from __future__ import annotations

import pytest

from stock_game.commands import parse_command


@pytest.mark.parametrize("text,kind,arg,qty", [
    ("股票帮助", "help", "", 0),
    ("持仓", "portfolio", "", 0),
    ("我的资产", "assets", "", 0),
    ("账户", "assets", "", 0),
    ("行情", "quote", "", 0),
    ("行情 MOCK001", "quote", "MOCK001", 0),
    ("行情 云岭白酒", "quote", "云岭白酒", 0),
    ("买入 MOCK001 10", "buy", "MOCK001", 10),
    ("买 云岭 5", "buy", "云岭", 5),
    ("卖出 C0001 20", "sell", "C0001", 20),
    ("卖 mock001 1", "sell", "mock001", 1),
    ("排行", "rank", "", 0),
    ("排行榜 5", "rank", "5", 0),
    ("股票排行10", "rank", "10", 0),
    ("注册公司 云岭奶茶", "register_company", "云岭奶茶", 0),
    ("创建公司云岭奶茶", "register_company", "云岭奶茶", 0),
    ("公司列表", "companies", "", 0),
    ("我的公司", "my_company", "", 0),
    ("公司详情 C0001", "company_detail", "C0001", 0),
    ("公司详情", "company_detail", "", 0),
])
def test_valid_commands(text, kind, arg, qty):
    command = parse_command(text)
    assert command.kind == kind
    assert command.arg == arg
    assert command.qty == qty


@pytest.mark.parametrize("text", [
    "", "   ", "今天天气不错", "买入", "买入 MOCK001", "买入 MOCK001 0",
    "卖出 MOCK001 数量", "开户", "股票", "重置炒股",
    "开始炒股", "模拟炒股", "重置炒股 确认", "重置炒股 confirm",
    "退出炒股", "结束炒股", "退出模拟炒股",
])
def test_invalid_or_foreign(text):
    assert parse_command(text).kind == ""


def test_buy_qty_is_integer():
    assert parse_command("买入 MOCK001 123").qty == 123
    assert parse_command("买入 MOCK001 １２３").qty == 123
