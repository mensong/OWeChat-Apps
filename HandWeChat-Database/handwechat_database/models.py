"""数据模型，字段与 WeChatBot/game/models.py 保持一致。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass
class Player:
    group_key: str
    name: str
    coins: int
    charm: float
    charm_anchor: str
    master: Optional[str]
    enslaved_at: Optional[str]
    is_phantom: int
    created_at: str
    last_seen_at: str
    last_signin_date: Optional[str]
    signin_streak: int
    last_work_at: Optional[str]
    last_rebel_at: Optional[str]
    last_interact_at: Optional[str]
    last_ransom_at: Optional[str]
    total_charm_gained: float
    total_gift_spent: int
    total_gift_charm: float
    spouse: Optional[str] = None
    married_at: Optional[str] = None
    last_job_at: Optional[str] = None
    last_rob_at: Optional[str] = None
    marriage_paid: int = 0
    coin_cents: int = 0


@dataclass
class DivorceRequest:
    group_key: str
    target: str
    requester: str
    created_at: str


@dataclass
class Proposal:
    group_key: str
    target: str
    proposer: str
    bride_price: int
    status: str
    created_at: str
    rejected_at: Optional[str] = None


@dataclass
class RedPacket:
    id: int
    group_key: str
    date: str
    total: int
    pieces: int
    remaining_amount: int
    remaining_pieces: int
    scheduled_at: str
    created_at: str
    opened_at: Optional[str]
    status: str
