"""指令解析：只做文本到命令的转换，不写 SQL、不发 HTTP。"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

EXACT = {
    "股票帮助": "help",
    "炒股帮助": "help",
    "持仓": "portfolio",
    "我的持仓": "portfolio",
    "资产": "assets",
    "我的资产": "assets",
    "账户": "assets",
    "我的账户": "assets",
    "公司列表": "companies",
    "我的公司": "my_company",
}


@dataclass(frozen=True)
class Command:
    kind: str = ""
    arg: str = ""
    qty: int = 0


def _normalize(text: str) -> str:
    norm = unicodedata.normalize("NFKC", text or "").strip()
    norm = re.sub(r"\s+", " ", norm)
    return norm.strip("。，、！？!?.;；:：")


def parse_command(text: str) -> Command:
    norm = _normalize(text)
    if not norm:
        return Command()
    if norm in EXACT:
        return Command(EXACT[norm])

    match = re.match(r"^(行情|报价)(?:\s+(\S{1,32}))?$", norm)
    if match:
        return Command("quote", (match.group(2) or "").strip())

    match = re.match(r"^(买入|买)\s+(\S{1,32})\s+([1-9]\d{0,6})$", norm)
    if match:
        return Command("buy", match.group(2), int(match.group(3)))

    match = re.match(r"^(卖出|卖)\s+(\S{1,32})\s+([1-9]\d{0,6})$", norm)
    if match:
        return Command("sell", match.group(2), int(match.group(3)))

    match = re.match(r"^(排行|排行榜|股票排行)(?:\s*(\d{0,2}))?$", norm)
    if match:
        return Command("rank", match.group(2) or "")

    match = re.match(r"^(注册公司|创建公司)\s*(.{1,16})$", norm)
    if match:
        return Command("register_company", match.group(2).strip())

    match = re.match(r"^公司详情\s*(\S{0,16})$", norm)
    if match:
        return Command("company_detail", match.group(1))

    return Command()
