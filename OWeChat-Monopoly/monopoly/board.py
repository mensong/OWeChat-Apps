# -*- coding: utf-8 -*-
"""精简版 28 格大富翁棋盘数据（8x8 单圈）。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

KIND_GO = "go"
KIND_PROPERTY = "property"
KIND_RAILROAD = "railroad"
KIND_UTILITY = "utility"
KIND_CHEST = "chest"
KIND_CHANCE = "chance"
KIND_TAX = "tax"
KIND_JAIL = "jail"
KIND_FREE_PARKING = "free_parking"
KIND_GO_TO_JAIL = "go_to_jail"


@dataclass(frozen=True)
class Tile:
    index: int
    name: str
    kind: str
    group: str = ""
    price: int = 0
    # 租金：0 栋（基础）、1~4 栋、旅馆，共 6 项
    rents: tuple[int, ...] = ()
    house_cost: int = 0
    amount: int = 0


BOARD: tuple[Tile, ...] = (
    Tile(0, "起点", KIND_GO),
    Tile(1, "地中海大道", KIND_PROPERTY, "brown", 60,
         (2, 10, 30, 90, 160, 250), 50),
    Tile(2, "公益金", KIND_CHEST),
    Tile(3, "波罗的海大道", KIND_PROPERTY, "brown", 60,
         (4, 20, 60, 180, 320, 450), 50),
    Tile(4, "所得税", KIND_TAX, amount=200),
    Tile(5, "雷丁铁路", KIND_RAILROAD, price=200),
    Tile(6, "东方大道", KIND_PROPERTY, "lightblue", 100,
         (6, 30, 90, 270, 400, 550), 50),
    Tile(7, "监狱/探监", KIND_JAIL),
    Tile(8, "佛蒙特大道", KIND_PROPERTY, "lightblue", 100,
         (6, 30, 90, 270, 400, 550), 50),
    Tile(9, "机会", KIND_CHANCE),
    Tile(10, "康涅狄格大道", KIND_PROPERTY, "lightblue", 120,
         (8, 40, 100, 300, 450, 600), 50),
    Tile(11, "电力公司", KIND_UTILITY, price=150),
    Tile(12, "圣查尔斯广场", KIND_PROPERTY, "pink", 140,
         (10, 50, 150, 450, 625, 750), 100),
    Tile(13, "州立大道", KIND_PROPERTY, "pink", 140,
         (10, 50, 150, 450, 625, 750), 100),
    Tile(14, "免费停车场", KIND_FREE_PARKING),
    Tile(15, "弗吉尼亚大道", KIND_PROPERTY, "pink", 160,
         (12, 60, 180, 500, 700, 900), 100),
    Tile(16, "宾夕法尼亚铁路", KIND_RAILROAD, price=200),
    Tile(17, "公益金", KIND_CHEST),
    Tile(18, "圣詹姆斯广场", KIND_PROPERTY, "orange", 180,
         (14, 70, 200, 550, 750, 950), 100),
    Tile(19, "田纳西大道", KIND_PROPERTY, "orange", 180,
         (14, 70, 200, 550, 750, 950), 100),
    Tile(20, "纽约大道", KIND_PROPERTY, "orange", 200,
         (16, 80, 220, 600, 800, 1000), 100),
    Tile(21, "入狱", KIND_GO_TO_JAIL),
    Tile(22, "肯塔基大道", KIND_PROPERTY, "red", 220,
         (18, 90, 250, 700, 875, 1050), 150),
    Tile(23, "机会", KIND_CHANCE),
    Tile(24, "印第安纳大道", KIND_PROPERTY, "red", 220,
         (18, 90, 250, 700, 875, 1050), 150),
    Tile(25, "伊利诺伊大道", KIND_PROPERTY, "red", 240,
         (20, 100, 300, 750, 925, 1100), 150),
    Tile(26, "奢侈税", KIND_TAX, amount=100),
    Tile(27, "自来水厂", KIND_UTILITY, price=150),
)

GROUPS: dict[str, tuple[int, ...]] = {
    "brown": (1, 3),
    "lightblue": (6, 8, 10),
    "pink": (12, 13, 15),
    "orange": (18, 19, 20),
    "red": (22, 24, 25),
}

GROUP_NAMES: dict[str, str] = {
    "brown": "棕色",
    "lightblue": "浅蓝",
    "pink": "粉红",
    "orange": "橙色",
    "red": "红色",
    "yellow": "黄色",
    "green": "绿色",
    "darkblue": "深蓝",
}

GROUP_COLORS: dict[str, str] = {
    "brown": "#8b5a2b",
    "lightblue": "#8fd3f4",
    "pink": "#e87fb3",
    "orange": "#f0a03c",
    "red": "#d64545",
    "yellow": "#e8c832",
    "green": "#3f9e4d",
    "darkblue": "#2f4fa0",
}

GROUP_FILLS: dict[str, str] = {
    "brown": "#eadfd2",
    "lightblue": "#e2f4fb",
    "pink": "#fbe6f0",
    "orange": "#fdf0dd",
    "red": "#fbe3e3",
    "yellow": "#fbf5d6",
    "green": "#e3f3e5",
    "darkblue": "#e2e8f7",
}


def board_fill(tile_item: Tile) -> str:
    if tile_item.kind == KIND_PROPERTY:
        return GROUP_FILLS.get(tile_item.group, "#f2f2f2")
    if tile_item.kind == KIND_RAILROAD:
        return "#e6e6e6"
    if tile_item.kind == KIND_UTILITY:
        return "#ececec"
    if tile_item.kind == KIND_TAX:
        return "#f5ebe0"
    if tile_item.kind in (KIND_CHANCE, KIND_CHEST):
        return "#eef2e6"
    if tile_item.kind == KIND_GO_TO_JAIL:
        return "#f6dcdc"
    if tile_item.kind == KIND_JAIL:
        return "#e8e8f0"
    return "#f0ede4"


RAILROADS: tuple[int, ...] = (5, 16)
UTILITIES: tuple[int, ...] = (11, 27)
JAIL_INDEX = 7
GO_INDEX = 0
GO_SALARY = 200
JAIL_FINE = 50
MORTGAGE_INTEREST = 0.1

GROUP_BY_TILE: dict[int, str] = {
    tile.index: tile.group for tile in BOARD if tile.kind == KIND_PROPERTY
}


def tile(index: int) -> Tile:
    return BOARD[index % len(BOARD)]


def find_tiles(text: str) -> list[Tile]:
    """按编号或名称片段查找地块，名称匹配优先。"""

    key = text.strip()
    if not key:
        return []
    by_name = [t for t in BOARD if key in t.name]
    if by_name:
        return by_name
    if key.isdigit():
        index = int(key)
        if 0 <= index < len(BOARD):
            return [BOARD[index]]
    return []


def price_of(index: int) -> int:
    return tile(index).price


def mortgage_value(index: int) -> int:
    return price_of(index) // 2


def unmortgage_cost(index: int) -> int:
    base = mortgage_value(index)
    return base + int(base * MORTGAGE_INTEREST + 0.999)


def group_indices(group: str) -> Iterable[int]:
    return GROUPS.get(group, ())
