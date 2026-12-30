"""指令解析：只做文本到命令的转换，不写 SQL、不发 HTTP。"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

EXACT = {
    "股票帮助": "help",
    "炒股帮助": "help",
    "金融帮助": "help",
    "持仓": "portfolio",
    "我的持仓": "portfolio",
    "资产": "assets",
    "我的资产": "assets",
    "账户": "assets",
    "我的账户": "assets",
    "公司列表": "companies",
    "我的公司": "my_company",
    "清仓": "clear_positions",
    "一键卖出": "clear_positions",
    "全部卖出": "clear_positions",
}


@dataclass(frozen=True)
class Command:
    kind: str = ""
    arg: str = ""
    qty: int = 0
    amount: int = 0


def _normalize(text: str) -> str:
    norm = unicodedata.normalize("NFKC", text or "").strip()
    norm = re.sub(r"\s+", " ", norm)
    return norm.strip("。，、！？!?.;；:：")


def parse_command(text: str) -> Command:
    norm = _normalize(text)
    if not norm:
        return Command()
    compact = re.sub(r"\s+", "", norm)
    if norm in EXACT:
        return Command(EXACT[norm])
    if compact in EXACT:
        return Command(EXACT[compact])

    match = re.match(r"^(行情|报价)(.*)$", compact)
    if match:
        arg = match.group(2)
        if len(arg) > 32:
            return Command()
        return Command("quote", arg)

    match = re.match(r"^(买入|买)\s*(.+?)[-\s]+([1-9]\d{0,6})$", norm)
    if match:
        return Command("buy", match.group(2).strip(), int(match.group(3)))
    match = re.match(r"^(买入|买(?!入))(.+)$", compact)
    if match and len(match.group(2)) <= 40:
        return Command("buy", match.group(2))

    match = re.match(r"^(卖出|卖)\s*(.+?)[-\s]+([1-9]\d{0,6})$", norm)
    if match:
        return Command("sell", match.group(2).strip(), int(match.group(3)))
    match = re.match(r"^(卖出|卖(?!出))(.+)$", compact)
    if match and len(match.group(2)) <= 40:
        return Command("sell", match.group(2))

    match = re.match(
        r"^(注册公司|创建公司)\s*(\S{1,16})\s+([1-9]\d{0,4})$", norm)
    if match:
        return Command("register_company", match.group(2),
                       amount=int(match.group(3)))
    match = re.match(r"^(注册公司|创建公司)(.+)$", compact)
    if match and len(match.group(2)) <= 21:
        return Command("register_company", match.group(2))

    match = re.match(r"^我的公司(.*)$", compact)
    if match:
        arg = match.group(1)
        if not arg:
            return Command("my_company")
        if len(arg) <= 16:
            return Command("company_detail", arg)

    match = re.match(r"^公司详情(.*)$", compact)
    if match and len(match.group(1)) <= 16:
        return Command("company_detail", match.group(1))

    return Command()
