"""每日群红包调度：在上半天随机时刻开一个红包并发公告。"""
from __future__ import annotations

import asyncio
import logging
from datetime import timedelta

from . import replies
from .config import Config
from .engine import Engine
from .rng import Rng
from .store_client import StoreClient
from .util import fmt_iso, parse_iso


class RedPacketScheduler:
    def __init__(self, store: StoreClient, engine: Engine, rng: Rng,
                 log: logging.Logger, queue=None, clock=None, tick_seconds: float = 30):
        self.store = store
        self.engine = engine
        self.rng = rng
        self.log = log
        self.queue = queue
        self.clock = clock or engine.clock
        self.tick_seconds = tick_seconds

    @property
    def cfg(self) -> Config:
        """跟随引擎热加载，不单独持有配置引用。"""
        return self.engine.cfg

    def tick(self, now) -> str | None:
        """执行一次调度；返回需要发送的公告文本（没有则 None）。"""
        total = self.cfg.get("redpacket_total_coins")
        pieces = self.cfg.get("redpacket_piece_count")
        if total <= 0 or pieces <= 0:
            return None
        group = self.engine.tracker.key
        if not group or self.engine.paused:
            return None
        date = now.date().isoformat()
        minutes = self.cfg.get("redpacket_grab_minutes")
        end = now.replace(hour=self.cfg.get("redpacket_window_end_hour"),
                          minute=0, second=0, microsecond=0)
        if minutes <= 0:
            self._close_previous_day(group, now)
        packet = self.store.get_red_packet(group, date)
        if packet is None:
            start = now.replace(hour=self.cfg.get("redpacket_window_start_hour"),
                                minute=0, second=0, microsecond=0)
            if now >= end:
                return None
            span = int((end - start).total_seconds())
            scheduled = start + timedelta(seconds=self.rng.randint(0, max(0, span - 1)))
            packet = self.store.create_red_packet(
                group, date, total, pieces, fmt_iso(scheduled), fmt_iso(now))
            if packet is None:
                return None
        if packet.status == "scheduled":
            # 窗口结束仍未发出去（服务当时不在线）就作废，避免深夜补发
            if now >= end + timedelta(minutes=minutes):
                self.store.close_red_packet(packet.id)
                return None
            if now < parse_iso(packet.scheduled_at):
                return None
            self.store.open_red_packet(packet.id, fmt_iso(now))
            return replies.redpacket_announce(
                packet.total, packet.pieces, minutes)
        if minutes > 0 and packet.status == "open" and packet.opened_at:
            expire_at = parse_iso(packet.opened_at) + timedelta(minutes=minutes)
            if now >= expire_at:
                self.store.close_red_packet(packet.id)
        return None

    def _close_previous_day(self, group: str, now) -> None:
        """分钟数为 0（当天不过期）时，跨天后收掉昨天的红包。"""
        yesterday = (now.date() - timedelta(days=1)).isoformat()
        packet = self.store.get_red_packet(group, yesterday)
        if packet is not None and packet.status != "closed":
            self.store.close_red_packet(packet.id)

    async def run(self) -> None:
        while True:
            try:
                text = self.tick(self.clock())
                if text and self.queue is not None:
                    self.queue.enqueue(text)
            except Exception:
                self.log.exception("red packet tick failed")
            await asyncio.sleep(self.tick_seconds)
