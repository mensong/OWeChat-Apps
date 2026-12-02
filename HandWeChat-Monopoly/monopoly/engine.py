# -*- coding: utf-8 -*-
"""大富翁规则引擎：只处理状态，不接触网络与渲染。"""

from __future__ import annotations

import random
from typing import Optional

from . import cards
from .board import (
    BOARD,
    GO_SALARY,
    GROUPS,
    GROUP_NAMES,
    JAIL_FINE,
    JAIL_INDEX,
    RAILROADS,
    UTILITIES,
    mortgage_value,
    tile,
    unmortgage_cost,
)
from .models import (
    PHASE_FINISHED,
    PHASE_LOBBY,
    PHASE_PLAYING,
    GameState,
    Player,
)


class RuleError(Exception):
    """玩家操作不合法，消息直接回给玩家。"""


class Engine:
    def __init__(
        self,
        state: GameState,
        *,
        start_money: int = 1500,
        max_rounds: int = 0,
        min_players: int = 2,
        rng: Optional[random.Random] = None,
    ) -> None:
        self.state = state
        self.start_money = int(start_money)
        self.max_rounds = int(max_rounds)
        self.min_players = max(1, int(min_players))
        self.rng = rng or random.SystemRandom()

    # ---------------------------------------------------------------- 大厅

    def add_player(self, name: str, max_players: int = 4) -> list[str]:
        if self.state.phase != PHASE_LOBBY:
            raise RuleError("对局已经开始了")
        if self.state.player(name) is not None:
            raise RuleError(f"{name} 已经在房间里了")
        if max_players > 0 and len(self.state.players) >= max_players:
            raise RuleError(f"房间已满（最多 {max_players} 人）")
        self.state.players.append(Player(name=name, cash=self.start_money))
        if not self.state.host:
            self.state.host = name
        return [f"{name} 加入大富翁，当前 {len(self.state.players)} 人"]

    def start_game(self) -> list[str]:
        if self.state.phase != PHASE_LOBBY:
            raise RuleError("对局已经开始了")
        if len(self.state.players) < self.min_players:
            raise RuleError(f"至少需要 {self.min_players} 位玩家")
        state = self.state
        state.phase = PHASE_PLAYING
        state.turn = 0
        state.round_no = 1
        state.dice = (0, 0)
        state.doubles = 0
        state.rolled = False
        state.pending = None
        state.paused = False
        state.winner = ""
        state.deeds = {}
        for player in state.players:
            player.cash = self.start_money
            player.position = 0
            player.in_jail = False
            player.jail_turns = 0
            player.jail_cards = 0
            player.bankrupt = False
        state.chance_order = list(range(len(cards.CHANCE)))
        self.rng.shuffle(state.chance_order)
        state.chance_pos = 0
        state.chest_order = list(range(len(cards.CHEST)))
        self.rng.shuffle(state.chest_order)
        state.chest_pos = 0
        first = state.current_player
        lines = [
            f"游戏开始！{len(state.players)} 位玩家，每人 {self.start_money}",
        ]
        if self.max_rounds:
            lines.append(f"最多 {self.max_rounds} 回合，到期按总资产判定胜负")
        lines.append(f"轮到 {first.name if first else '?'}，输入「摇」")
        return lines

    # ---------------------------------------------------------------- 回合

    def roll(self, name: str) -> list[str]:
        player = self._require_current(name)
        if self.state.pending is not None:
            raise RuleError("请先处理当前的购买选择：买 或 过")
        if self.state.rolled:
            raise RuleError("本回合已经掷过骰子，输入「完」")

        msgs: list[str] = []
        d1 = self.rng.randint(1, 6)
        d2 = self.rng.randint(1, 6)
        total = d1 + d2
        doubles = d1 == d2
        self.state.dice = (d1, d2)
        msgs.append(f"骰子：{d1} + {d2} = {total}")

        if player.in_jail:
            self._jail_roll(player, total, doubles, msgs)
            return msgs

        if doubles:
            self.state.doubles += 1
            if self.state.doubles >= 3:
                msgs.append(f"{name} 连续三次对子，直接入狱")
                self._send_to_jail(player, msgs)
                self.state.rolled = True
                self.state.doubles = 0
                return msgs
        else:
            self.state.doubles = 0

        self.state.rolled = True
        self._move(player, total, msgs)
        if not player.bankrupt:
            self._land(player, msgs, total)

        if player.bankrupt or self.state.pending is not None:
            return msgs
        if player.in_jail:
            self.state.doubles = 0
            self.state.rolled = True
            return msgs
        if doubles and self.state.doubles > 0:
            msgs.append(f"{name} 掷出对子，可以再掷一次")
            self.state.rolled = False
        return msgs

    def buy(self, name: str) -> list[str]:
        player = self._require_current(name)
        pending = self.state.pending
        if not pending or pending.get("kind") != "buy" or pending.get("player") != name:
            raise RuleError("现在没有待购买的地产")
        index = int(pending["tile"])
        price = tile(index).price
        if player.cash < price:
            raise RuleError(f"现金不足，{tile(index).name} 售价 {price}，只能「过」")
        player.cash -= price
        deed = self.state.deed(index)
        deed.owner = name
        deed.houses = 0
        deed.mortgaged = False
        self.state.pending = None
        msgs = [f"{name} 买下 {tile(index).name}（-{price}，余额 {player.cash}）"]
        self._allow_extra_roll(name, msgs)
        return msgs

    def decline(self, name: str) -> list[str]:
        self._require_current(name)
        pending = self.state.pending
        if not pending or pending.get("kind") != "buy" or pending.get("player") != name:
            raise RuleError("现在没有待放弃的地产")
        index = int(pending["tile"])
        self.state.pending = None
        msgs = [f"{name} 放弃购买 {tile(index).name}，地产留在银行"]
        self._allow_extra_roll(name, msgs)
        return msgs

    def end_turn(self, name: str) -> list[str]:
        self._require_current(name)
        if self.state.pending is not None:
            raise RuleError("请先处理购买选择")
        if not self.state.rolled and self.state.doubles == 0:
            raise RuleError("本回合还没掷骰子")
        msgs: list[str] = []
        self._next_turn(msgs)
        return msgs

    def force_end_turn(self) -> list[str]:
        if self.state.phase != PHASE_PLAYING:
            return []
        msgs: list[str] = []
        if self.state.pending is not None:
            index = int(self.state.pending.get("tile", 0))
            msgs.append(f"超时，自动放弃购买 {tile(index).name}")
            self.state.pending = None
        msgs.append("回合超时，自动跳过")
        self._next_turn(msgs)
        return msgs

    # ---------------------------------------------------------------- 监狱

    def pay_bail(self, name: str) -> list[str]:
        player = self._require_current(name)
        if not player.in_jail:
            raise RuleError("你不在监狱")
        if self.state.rolled:
            raise RuleError("本回合已经掷过骰子")
        msgs = [f"{name} 支付保释金 {JAIL_FINE}"]
        self._pay(player, JAIL_FINE, "", msgs)
        if player.bankrupt:
            return msgs
        player.in_jail = False
        player.jail_turns = 0
        msgs.append(f"{name} 出狱，可以掷骰子了")
        return msgs

    def use_jail_card(self, name: str) -> list[str]:
        player = self._require_current(name)
        if not player.in_jail:
            raise RuleError("你不在监狱")
        if player.jail_cards <= 0:
            raise RuleError("你没有出狱卡")
        if self.state.rolled:
            raise RuleError("本回合已经掷过骰子")
        player.jail_cards -= 1
        player.in_jail = False
        player.jail_turns = 0
        return [f"{name} 使用出狱卡，离开监狱（剩余 {player.jail_cards} 张）"]

    # ---------------------------------------------------------------- 建造

    def build(self, name: str, target: str = "") -> list[str]:
        player = self._require_current(name)
        buildable = self._buildable(name)
        if not buildable:
            raise RuleError(self._build_hint(name))
        if target:
            matched = [
                index
                for index in buildable
                if target == str(index) or target in tile(index).name
            ]
            if not matched:
                names = "、".join(tile(i).name for i in buildable)
                raise RuleError(f"无法在「{target}」建造，可建造：{names}")
            index = matched[0]
        elif len(buildable) == 1:
            index = buildable[0]
        else:
            names = "、".join(
                f"{tile(i).name}({tile(i).house_cost})" for i in buildable
            )
            raise RuleError(f"可建造的地产：{names}；用「建 地块名」指定")
        item = tile(index)
        if player.cash < item.house_cost:
            raise RuleError(f"现金不足，建造需要 {item.house_cost}")
        player.cash -= item.house_cost
        deed = self.state.deed(index)
        deed.houses += 1
        if deed.houses >= 5:
            return [f"{name} 在 {item.name} 建成旅馆（-{item.house_cost}）"]
        return [
            f"{name} 在 {item.name} 建了第 {deed.houses} 栋房屋"
            f"（-{item.house_cost}，余额 {player.cash}）"
        ]

    def _buildable(self, name: str) -> list[int]:
        result: list[int] = []
        for index, deed in list(self.state.deeds.items()):
            item = tile(index)
            if deed.owner != name or item.kind != "property" or deed.houses >= 5:
                continue
            group = GROUPS.get(item.group, ())
            if not group:
                continue
            if any(self.state.deed(i).owner != name for i in group):
                continue
            if any(self.state.deed(i).mortgaged for i in group):
                continue
            if deed.houses != min(self.state.deed(i).houses for i in group):
                continue
            result.append(index)
        return sorted(result)

    def _build_hint(self, name: str) -> str:
        owned_groups = set()
        for index, deed in self.state.deeds.items():
            if deed.owner == name and tile(index).kind == "property":
                owned_groups.add(tile(index).group)
        for group in owned_groups:
            indices = GROUPS[group]
            if all(self.state.deed(i).owner == name for i in indices):
                if any(self.state.deed(i).mortgaged for i in indices):
                    return f"「{GROUP_NAMES[group]}」色组还有抵押地产，无法建造"
                if all(self.state.deed(i).houses >= 5 for i in indices):
                    return f"「{GROUP_NAMES[group]}」色组已经全部建成旅馆"
                return "需要平均建造：先补足房屋较少的地产"
        return "需要先集齐同一色组的全部地产才能建造"

    # ---------------------------------------------------------------- 抵押

    def mortgage(self, name: str, target: str = "") -> list[str]:
        self._require_current(name)
        index = self._owned_target(name, target, "押")
        deed = self.state.deed(index)
        if deed.mortgaged:
            raise RuleError(f"{tile(index).name} 已经抵押")
        if deed.houses > 0:
            raise RuleError("请先卖掉该地产上的房屋")
        deed.mortgaged = True
        value = mortgage_value(index)
        player = self.state.player(name)
        player.cash += value
        return [f"{name} 抵押 {tile(index).name}，获得 {value}"]

    def unmortgage(self, name: str, target: str = "") -> list[str]:
        self._require_current(name)
        index = self._owned_target(name, target, "赎")
        deed = self.state.deed(index)
        if not deed.mortgaged:
            raise RuleError(f"{tile(index).name} 没有抵押")
        cost = unmortgage_cost(index)
        player = self.state.player(name)
        if player.cash < cost:
            raise RuleError(f"赎回需要 {cost}，现金不足")
        player.cash -= cost
        deed.mortgaged = False
        return [f"{name} 赎回 {tile(index).name}（-{cost}）"]

    def _owned_target(self, name: str, target: str, action: str) -> int:
        if not target:
            raise RuleError(f"请指定地块，例如「{action} 地中海大道」")
        for index, deed in self.state.deeds.items():
            if deed.owner != name:
                continue
            if target == str(index) or target in tile(index).name:
                return index
        raise RuleError(f"你没有找到匹配「{target}」的地产")

    # ---------------------------------------------------------------- 结束

    def finish(self, name: str) -> list[str]:
        if self.state.phase != PHASE_PLAYING:
            raise RuleError("当前没有进行中的对局")
        if name != self.state.host:
            raise RuleError("只有房主可以结束对局")
        return self._finish("房主结束了游戏")

    def _finish(self, reason: str) -> list[str]:
        state = self.state
        state.phase = PHASE_FINISHED
        state.pending = None
        state.paused = False
        active = state.active_players()
        if active:
            best = max(active, key=lambda p: self.net_worth(p.name))
            state.winner = best.name
            return [
                f"{reason}。总资产最高：{best.name}（{self.net_worth(best.name)}）",
                "对局结束，输入「开始大富翁」可以再来一局",
            ]
        return [f"{reason}。对局结束"]

    def net_worth(self, name: str) -> int:
        player = self.state.player(name)
        if player is None:
            return 0
        total = player.cash
        for index, deed in self.state.deeds.items():
            if deed.owner != name:
                continue
            item = tile(index)
            total += item.price if not deed.mortgaged else mortgage_value(index)
            total += item.house_cost * deed.houses
        return total

    # ---------------------------------------------------------------- 内部

    def _require_current(self, name: str) -> Player:
        if self.state.phase != PHASE_PLAYING:
            raise RuleError("当前没有进行中的对局")
        player = self.state.player(name)
        if player is None:
            raise RuleError("你不在本局")
        if player.bankrupt:
            raise RuleError("你已破产")
        current = self.state.current_player
        if current is None or current.name != name:
            raise RuleError(f"还没轮到你，当前是 {current.name if current else '?'}")
        return player

    def _allow_extra_roll(self, name: str, msgs: list[str]) -> None:
        if 0 < self.state.doubles < 3:
            self.state.rolled = False
            msgs.append(f"{name} 掷出对子，可以再掷一次")

    def _jail_roll(
        self, player: Player, total: int, doubles: bool, msgs: list[str]
    ) -> None:
        if doubles:
            player.in_jail = False
            player.jail_turns = 0
            self.state.rolled = True
            self.state.doubles = 0
            msgs.append(f"{player.name} 掷出对子，出狱并前进 {total} 步")
            self._move(player, total, msgs)
            if not player.bankrupt:
                self._land(player, msgs, total)
            return

        player.jail_turns += 1
        self.state.doubles = 0
        if player.jail_turns < 3:
            self.state.rolled = True
            msgs.append(
                f"{player.name} 未掷出对子，仍在监狱"
                f"（第 {player.jail_turns}/3 回合）"
            )
            return

        msgs.append(f"{player.name} 第三次出狱失败，强制支付 {JAIL_FINE}")
        self._pay(player, JAIL_FINE, "", msgs)
        if player.bankrupt:
            return
        player.in_jail = False
        player.jail_turns = 0
        self.state.rolled = True
        msgs.append(f"{player.name} 出狱并前进 {total} 步")
        self._move(player, total, msgs)
        if not player.bankrupt:
            self._land(player, msgs, total)

    def _move(self, player: Player, steps: int, msgs: list[str]) -> None:
        start = player.position
        player.position = (start + steps) % len(BOARD)
        passed_go = steps > 0 and player.position < start
        item = tile(player.position)
        msgs.append(
            f"{player.name} 前进 {steps} 步，到达 {item.name}({player.position})"
        )
        if passed_go:
            player.cash += GO_SALARY
            msgs.append(f"{player.name} 经过起点，领取 {GO_SALARY}")

    def _move_back(self, player: Player, steps: int, msgs: list[str]) -> None:
        player.position = (player.position - steps) % len(BOARD)
        item = tile(player.position)
        msgs.append(f"{player.name} 后退 {steps} 步，到达 {item.name}({player.position})")

    def _advance_to(self, player: Player, target: int, msgs: list[str]) -> None:
        steps = (target - player.position) % len(BOARD)
        if steps == 0:
            msgs.append(f"{player.name} 已经在 {tile(target).name}，原地处理")
            return
        self._move(player, steps, msgs)

    def _land(
        self, player: Player, msgs: list[str], dice_total: int, depth: int = 0
    ) -> None:
        if player.bankrupt:
            return
        item = tile(player.position)
        if item.kind in ("property", "railroad", "utility"):
            self._land_property(player, item.index, dice_total, msgs)
        elif item.kind == "chance":
            self._draw(player, "chance", dice_total, msgs, depth)
        elif item.kind == "chest":
            self._draw(player, "chest", dice_total, msgs, depth)
        elif item.kind == "tax":
            msgs.append(f"{player.name} 支付 {item.name} {item.amount}")
            self._pay(player, item.amount, "", msgs)
        elif item.kind == "go_to_jail":
            self._send_to_jail(player, msgs)
        elif item.kind == "free_parking":
            msgs.append(f"{player.name} 停在免费停车场，无效果")
        elif item.kind == "jail":
            msgs.append(f"{player.name} 只是探监，无效果")
        elif item.kind == "go":
            msgs.append(f"{player.name} 停在起点")

    def _land_property(
        self, player: Player, index: int, dice_total: int, msgs: list[str]
    ) -> None:
        item = tile(index)
        deed = self.state.deed(index)
        if not deed.owner:
            self.state.pending = {"kind": "buy", "player": player.name, "tile": index}
            msgs.append(
                f"{item.name} 无主，售价 {item.price}；输入「买」或「过」"
            )
            return
        if deed.owner == player.name:
            msgs.append(f"{item.name} 是你自己的地产")
            return
        if deed.mortgaged:
            msgs.append(f"{item.name} 已抵押，免租")
            return
        rent = self._rent(index, dice_total)
        msgs.append(f"{player.name} 向 {deed.owner} 支付 {item.name} 租金 {rent}")
        self._pay(player, rent, deed.owner, msgs)

    def _rent(self, index: int, dice_total: int) -> int:
        item = tile(index)
        deed = self.state.deed(index)
        if not deed.owner or deed.mortgaged:
            return 0
        if item.kind == "property":
            if deed.houses > 0:
                return item.rents[min(deed.houses, 5)]
            group = GROUPS.get(item.group, ())
            if group and all(
                self.state.deed(i).owner == deed.owner
                and not self.state.deed(i).mortgaged
                for i in group
            ):
                return item.rents[0] * 2
            return item.rents[0]
        if item.kind == "railroad":
            count = sum(
                1 for i in RAILROADS if self.state.deed(i).owner == deed.owner
            )
            return 25 * (2 ** max(0, count - 1))
        if item.kind == "utility":
            count = sum(
                1 for i in UTILITIES if self.state.deed(i).owner == deed.owner
            )
            return dice_total * (10 if count >= 2 else 4)
        return 0

    def _draw(
        self,
        player: Player,
        deck: str,
        dice_total: int,
        msgs: list[str],
        depth: int,
    ) -> None:
        if depth > 4:
            return
        card = self._next_card(deck)
        label = "机会" if deck == "chance" else "公益金"
        msgs.append(f"{label}：{card.text}")

        if card.action == cards.ACTION_ADVANCE:
            self._advance_to(player, card.target, msgs)
            self._land(player, msgs, dice_total, depth + 1)
        elif card.action == cards.ACTION_BACK:
            self._move_back(player, card.amount, msgs)
            self._land(player, msgs, dice_total, depth + 1)
        elif card.action == cards.ACTION_NEAREST:
            target = self._nearest(player.position, card.nearest)
            steps = (target - player.position) % len(BOARD)
            self._move(player, steps, msgs)
            self._resolve_nearest(player, target, card.nearest, dice_total, msgs)
        elif card.action == cards.ACTION_COLLECT:
            player.cash += card.amount
            msgs.append(f"{player.name} 收取 {card.amount}（余额 {player.cash}）")
        elif card.action == cards.ACTION_PAY:
            self._pay(player, card.amount, "", msgs)
        elif card.action == cards.ACTION_JAIL_CARD:
            player.jail_cards += 1
            msgs.append(f"{player.name} 获得出狱卡（{player.jail_cards} 张）")
        elif card.action == cards.ACTION_GO_TO_JAIL:
            self._send_to_jail(player, msgs)
        elif card.action == cards.ACTION_REPAIRS:
            houses = 0
            hotels = 0
            for index, deed in self.state.deeds.items():
                if deed.owner != player.name:
                    continue
                if deed.houses >= 5:
                    hotels += 1
                else:
                    houses += deed.houses
            cost = houses * card.per_house + hotels * card.per_hotel
            msgs.append(
                f"{player.name} 需支付维修费 {cost}（房屋 {houses}，旅馆 {hotels}）"
            )
            self._pay(player, cost, "", msgs)
        elif card.action == cards.ACTION_PAY_EACH:
            for other in self.state.active_players():
                if other.name == player.name:
                    continue
                if player.bankrupt:
                    break
                msgs.append(f"{player.name} 向 {other.name} 支付 {card.amount}")
                self._pay(player, card.amount, other.name, msgs)
        elif card.action == cards.ACTION_COLLECT_EACH:
            for other in self.state.active_players():
                if other.name == player.name:
                    continue
                msgs.append(f"{other.name} 向 {player.name} 支付 {card.amount}")
                self._pay(other, card.amount, player.name, msgs)

    def _resolve_nearest(
        self,
        player: Player,
        index: int,
        nearest: str,
        dice_total: int,
        msgs: list[str],
    ) -> None:
        deed = self.state.deed(index)
        item = tile(index)
        if not deed.owner:
            self.state.pending = {"kind": "buy", "player": player.name, "tile": index}
            msgs.append(f"{item.name} 无主，售价 {item.price}；输入「买」或「过」")
            return
        if deed.owner == player.name or deed.mortgaged:
            msgs.append(f"{item.name} 无租金")
            return
        if nearest == "railroad":
            rent = self._rent(index, dice_total) * 2
            msgs.append(f"{player.name} 向 {deed.owner} 支付双倍铁路租金 {rent}")
            self._pay(player, rent, deed.owner, msgs)
        else:
            rent = dice_total * 10
            msgs.append(f"{player.name} 向 {deed.owner} 支付公用事业租金 {rent}")
            self._pay(player, rent, deed.owner, msgs)

    def _nearest(self, position: int, kind: str) -> int:
        targets = RAILROADS if kind == "railroad" else UTILITIES
        best = min(targets, key=lambda target: (target - position) % len(BOARD))
        return best

    def _next_card(self, deck: str) -> cards.Card:
        state = self.state
        if deck == "chance":
            order = state.chance_order
            if not order or state.chance_pos >= len(order):
                order = list(range(len(cards.CHANCE)))
                self.rng.shuffle(order)
                state.chance_order = order
                state.chance_pos = 0
            index = order[state.chance_pos]
            state.chance_pos += 1
            return cards.CHANCE[index]
        order = state.chest_order
        if not order or state.chest_pos >= len(order):
            order = list(range(len(cards.CHEST)))
            self.rng.shuffle(order)
            state.chest_order = order
            state.chest_pos = 0
        index = order[state.chest_pos]
        state.chest_pos += 1
        return cards.CHEST[index]

    def _send_to_jail(self, player: Player, msgs: list[str]) -> None:
        player.position = JAIL_INDEX
        player.in_jail = True
        player.jail_turns = 0
        msgs.append(f"{player.name} 进入监狱")

    def _pay(self, player: Player, amount: int, creditor: str, msgs: list[str]) -> None:
        amount = int(amount)
        if amount <= 0 or player.bankrupt:
            return
        if player.cash >= amount:
            player.cash -= amount
            if creditor:
                target = self.state.player(creditor)
                if target is not None and not target.bankrupt:
                    target.cash += amount
            return

        self._raise_cash(player, amount, msgs)
        if player.cash >= amount:
            player.cash -= amount
            if creditor:
                target = self.state.player(creditor)
                if target is not None and not target.bankrupt:
                    target.cash += amount
            return

        self._bankrupt(player, creditor, msgs)

    def _raise_cash(self, player: Player, need: int, msgs: list[str]) -> None:
        gained = 0
        while player.cash < need:
            owned = [
                (index, deed)
                for index, deed in self.state.deeds.items()
                if deed.owner == player.name and deed.houses > 0
            ]
            if not owned:
                break
            index, deed = max(
                owned, key=lambda pair: (pair[1].houses, tile(pair[0]).house_cost)
            )
            item = tile(index)
            units = 5 if deed.houses >= 5 else 1
            value = item.house_cost * units // 2
            deed.houses -= 1
            player.cash += value
            gained += value
        if gained:
            msgs.append(f"{player.name} 变卖建筑，共获得 {gained}")

        mortgaged: list[str] = []
        while player.cash < need:
            owned = [
                (index, deed)
                for index, deed in self.state.deeds.items()
                if deed.owner == player.name
                and not deed.mortgaged
                and deed.houses == 0
            ]
            if not owned:
                break
            index, deed = max(owned, key=lambda pair: tile(pair[0]).price)
            deed.mortgaged = True
            value = mortgage_value(index)
            player.cash += value
            mortgaged.append(f"{tile(index).name}(+{value})")
        if mortgaged:
            msgs.append(f"{player.name} 抵押地产：{'、'.join(mortgaged)}")

    def _bankrupt(self, player: Player, creditor: str, msgs: list[str]) -> None:
        player.bankrupt = True
        target = self.state.player(creditor) if creditor else None
        if target is not None and target.bankrupt:
            target = None

        for index, deed in self.state.deeds.items():
            if deed.owner != player.name:
                continue
            if deed.houses > 0:
                units = 5 if deed.houses >= 5 else deed.houses
                player.cash += tile(index).house_cost * units // 2
                deed.houses = 0

        if target is not None:
            target.cash += player.cash
            for deed in self.state.deeds.values():
                if deed.owner == player.name:
                    deed.owner = target.name
            msgs.append(
                f"{player.name} 破产，现金与地产归 {target.name}"
            )
        else:
            for deed in self.state.deeds.values():
                if deed.owner == player.name:
                    deed.owner = ""
                    deed.houses = 0
                    deed.mortgaged = False
            msgs.append(f"{player.name} 破产，资产收归银行")
        player.cash = 0
        player.in_jail = False
        player.jail_turns = 0

        if self.state.pending and self.state.pending.get("player") == player.name:
            self.state.pending = None

        active = self.state.active_players()
        if len(active) <= 1:
            winner = active[0].name if active else ""
            self.state.phase = PHASE_FINISHED
            self.state.winner = winner
            self.state.paused = False
            self.state.pending = None
            if winner:
                msgs.append(f"游戏结束，{winner} 是最后的赢家！")
            else:
                msgs.append("游戏结束")
            return

        current = self.state.current_player
        if current is None or current.name == player.name:
            self._next_turn(msgs)

    def _next_turn(self, msgs: list[str]) -> None:
        state = self.state
        active = state.active_players()
        if len(active) <= 1 and len(state.players) > 1:
            winner = active[0].name if active else ""
            state.phase = PHASE_FINISHED
            state.winner = winner
            state.pending = None
            if winner:
                msgs.append(f"游戏结束，{winner} 是最后的赢家！")
            return
        start = state.turn
        for offset in range(1, len(state.players) + 1):
            index = (start + offset) % len(state.players)
            if state.players[index].bankrupt:
                continue
            state.turn = index
            if index <= start:
                state.round_no += 1
            break
        if self.max_rounds and state.round_no > self.max_rounds:
            msgs.extend(self._finish(f"达到 {self.max_rounds} 回合上限"))
            return
        state.dice = (0, 0)
        state.doubles = 0
        state.rolled = False
        state.pending = None
