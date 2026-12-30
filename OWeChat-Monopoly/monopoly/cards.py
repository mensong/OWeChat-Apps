# -*- coding: utf-8 -*-
"""机会与公益金牌堆。"""

from __future__ import annotations

from dataclasses import dataclass

ACTION_ADVANCE = "advance"
ACTION_BACK = "back"
ACTION_NEAREST = "nearest"
ACTION_COLLECT = "collect"
ACTION_PAY = "pay"
ACTION_JAIL_CARD = "jail_card"
ACTION_GO_TO_JAIL = "go_to_jail"
ACTION_REPAIRS = "repairs"
ACTION_PAY_EACH = "pay_each"
ACTION_COLLECT_EACH = "collect_each"


@dataclass(frozen=True)
class Card:
    text: str
    action: str
    amount: int = 0
    target: int = 0
    nearest: str = ""
    per_house: int = 0
    per_hotel: int = 0


CHANCE: tuple[Card, ...] = (
    Card("前进到起点，领取 200", ACTION_ADVANCE, target=0),
    Card("前进到伊利诺伊大道", ACTION_ADVANCE, target=25),
    Card("前进到圣查尔斯广场", ACTION_ADVANCE, target=12),
    Card("前进到最近的自来水厂或电力公司", ACTION_NEAREST, nearest="utility"),
    Card("前进到最近的铁路，支付双倍租金", ACTION_NEAREST, nearest="railroad"),
    Card("前进到最近的铁路，支付双倍租金", ACTION_NEAREST, nearest="railroad"),
    Card("银行红利，收取 50", ACTION_COLLECT, amount=50),
    Card("获得一张出狱卡", ACTION_JAIL_CARD),
    Card("后退三格", ACTION_BACK, amount=3),
    Card("直接入狱，不得经过起点", ACTION_GO_TO_JAIL),
    Card("房屋整修：每栋房屋 25，每栋旅馆 100", ACTION_REPAIRS,
         per_house=25, per_hotel=100),
    Card("超速罚款 15", ACTION_PAY, amount=15),
    Card("乘火车前往雷丁铁路", ACTION_ADVANCE, target=5),
    Card("前进到肯塔基大道", ACTION_ADVANCE, target=22),
    Card("当选董事长，向每位玩家支付 50", ACTION_PAY_EACH, amount=50),
    Card("建筑贷款到期，收取 150", ACTION_COLLECT, amount=150),
)

CHEST: tuple[Card, ...] = (
    Card("前进到起点，领取 200", ACTION_ADVANCE, target=0),
    Card("银行结算错误，收取 200", ACTION_COLLECT, amount=200),
    Card("支付医药费 50", ACTION_PAY, amount=50),
    Card("出售股票，收取 50", ACTION_COLLECT, amount=50),
    Card("获得一张出狱卡", ACTION_JAIL_CARD),
    Card("直接入狱，不得经过起点", ACTION_GO_TO_JAIL),
    Card("假日基金到期，收取 100", ACTION_COLLECT, amount=100),
    Card("退税，收取 20", ACTION_COLLECT, amount=20),
    Card("今天是你生日，每位玩家给你 10", ACTION_COLLECT_EACH, amount=10),
    Card("人寿保险到期，收取 100", ACTION_COLLECT, amount=100),
    Card("支付医院费用 100", ACTION_PAY, amount=100),
    Card("支付学费 50", ACTION_PAY, amount=50),
    Card("咨询服务费，收取 25", ACTION_COLLECT, amount=25),
    Card("街道整修：每栋房屋 40，每栋旅馆 115", ACTION_REPAIRS,
         per_house=40, per_hotel=115),
    Card("选美比赛二等奖，收取 10", ACTION_COLLECT, amount=10),
    Card("继承遗产 100", ACTION_COLLECT, amount=100),
)
