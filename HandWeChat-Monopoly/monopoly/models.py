# -*- coding: utf-8 -*-
"""游戏状态模型与序列化。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from .board import BOARD


PHASE_LOBBY = "lobby"
PHASE_PLAYING = "playing"
PHASE_FINISHED = "finished"


@dataclass
class Player:
    name: str
    cash: int = 1500
    position: int = 0
    in_jail: bool = False
    jail_turns: int = 0
    jail_cards: int = 0
    bankrupt: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "cash": self.cash,
            "position": self.position,
            "in_jail": self.in_jail,
            "jail_turns": self.jail_turns,
            "jail_cards": self.jail_cards,
            "bankrupt": self.bankrupt,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Player":
        return cls(
            name=str(data.get("name") or ""),
            cash=int(data.get("cash") or 0),
            position=int(data.get("position") or 0) % len(BOARD),
            in_jail=bool(data.get("in_jail")),
            jail_turns=int(data.get("jail_turns") or 0),
            jail_cards=int(data.get("jail_cards") or 0),
            bankrupt=bool(data.get("bankrupt")),
        )


@dataclass
class Deed:
    owner: str = ""
    houses: int = 0
    mortgaged: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "owner": self.owner,
            "houses": self.houses,
            "mortgaged": self.mortgaged,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Deed":
        return cls(
            owner=str(data.get("owner") or ""),
            houses=int(data.get("houses") or 0),
            mortgaged=bool(data.get("mortgaged")),
        )


@dataclass
class GameState:
    chat_title: str
    host: str
    phase: str = PHASE_LOBBY
    players: list[Player] = field(default_factory=list)
    deeds: dict[int, Deed] = field(default_factory=dict)
    turn: int = 0
    round_no: int = 1
    dice: tuple[int, int] = (0, 0)
    doubles: int = 0
    rolled: bool = False
    pending: Optional[dict[str, Any]] = None
    paused: bool = False
    winner: str = ""
    chance_order: list[int] = field(default_factory=list)
    chance_pos: int = 0
    chest_order: list[int] = field(default_factory=list)
    chest_pos: int = 0
    created_at: str = ""
    updated_at: str = ""

    @property
    def current_player(self) -> Optional[Player]:
        if not self.players:
            return None
        if 0 <= self.turn < len(self.players):
            candidate = self.players[self.turn]
            if not candidate.bankrupt:
                return candidate
        return None

    def player(self, name: str) -> Optional[Player]:
        for item in self.players:
            if item.name == name:
                return item
        return None

    def active_players(self) -> list[Player]:
        return [p for p in self.players if not p.bankrupt]

    def deed(self, index: int) -> Deed:
        deed = self.deeds.get(index)
        if deed is None:
            deed = Deed()
            self.deeds[index] = deed
        return deed

    def to_dict(self) -> dict[str, Any]:
        return {
            "chat_title": self.chat_title,
            "host": self.host,
            "phase": self.phase,
            "players": [p.to_dict() for p in self.players],
            "deeds": {str(k): v.to_dict() for k, v in self.deeds.items()},
            "turn": self.turn,
            "round_no": self.round_no,
            "dice": list(self.dice),
            "doubles": self.doubles,
            "rolled": self.rolled,
            "pending": self.pending,
            "paused": self.paused,
            "winner": self.winner,
            "chance_order": self.chance_order,
            "chance_pos": self.chance_pos,
            "chest_order": self.chest_order,
            "chest_pos": self.chest_pos,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "GameState":
        state = cls(
            chat_title=str(data.get("chat_title") or ""),
            host=str(data.get("host") or ""),
            phase=str(data.get("phase") or PHASE_LOBBY),
            turn=int(data.get("turn") or 0),
            round_no=int(data.get("round_no") or 1),
            doubles=int(data.get("doubles") or 0),
            rolled=bool(data.get("rolled")),
            pending=data.get("pending") if isinstance(data.get("pending"), dict) else None,
            paused=bool(data.get("paused")),
            winner=str(data.get("winner") or ""),
            chance_order=[int(x) for x in data.get("chance_order") or []],
            chance_pos=int(data.get("chance_pos") or 0),
            chest_order=[int(x) for x in data.get("chest_order") or []],
            chest_pos=int(data.get("chest_pos") or 0),
            created_at=str(data.get("created_at") or ""),
            updated_at=str(data.get("updated_at") or ""),
        )
        state.players = [
            Player.from_dict(item)
            for item in data.get("players") or []
            if isinstance(item, dict) and item.get("name")
        ]
        raw_deeds = data.get("deeds") or {}
        if isinstance(raw_deeds, dict):
            for key, value in raw_deeds.items():
                try:
                    index = int(key)
                except (TypeError, ValueError):
                    continue
                if 0 <= index < len(BOARD) and isinstance(value, dict):
                    state.deeds[index] = Deed.from_dict(value)
        dice = data.get("dice") or [0, 0]
        if isinstance(dice, (list, tuple)) and len(dice) == 2:
            state.dice = (int(dice[0]), int(dice[1]))
        return state
