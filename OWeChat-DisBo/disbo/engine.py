# -*- coding: utf-8 -*-
"""骰子猜大小状态机。

一次监听只绑定一个会话，因此引擎只维护一局游戏。每轮投注窗口结束时
掷一颗骰子开奖：1~3 为小，4~6 为大。下注即扣本金，赢家开奖时返还
双倍本金，输家本金不退。
"""

from __future__ import annotations

import asyncio
import logging
import random
import re
import time
import unicodedata
import uuid
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Optional

from . import messages as msg
from .config import GameConfig
from .database import DatabaseError, InsufficientCoins, short_key_part

SIDE_BIG = "大"
SIDE_SMALL = "小"

CMD_START = "猜大小"
CMD_END = "结束骰子"
CMD_HELP = "帮助"

STATE_BETTING = "betting"
STATE_IDLE = "idle"

_BET_RE = re.compile(r"^(?:押)?\s*(大|小)\s*(\d{1,9})$")
_TRAILING_COUNT_RE = re.compile(r"[（(]\s*\d+\s*人?\s*[)）]\s*$")


def normalize_text(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "").strip()


def normalize_group(title: str) -> str:
    """会话名归一化：NFKC、去空白、去掉结尾的「括号 + 人数」。"""
    text = unicodedata.normalize("NFKC", title or "").strip()
    while True:
        stripped = _TRAILING_COUNT_RE.sub("", text).strip()
        if stripped == text:
            break
        text = stripped
    return re.sub(r"\s+", "", text)


def parse_bet(text: str) -> Optional[tuple[str, int]]:
    """解析「大 100」「小200」「押大 50」等投注格式。"""
    normalized = normalize_text(text)
    normalized = re.sub(r"\s+", " ", normalized)
    match = _BET_RE.match(normalized)
    if match is None:
        return None
    return match.group(1), int(match.group(2))


@dataclass
class Bet:
    player: str
    side: str
    amount: int
    dispatch_id: str
    updated_at: float


@dataclass
class Round:
    round_id: str
    number: int
    bets: dict = field(default_factory=dict)
    deadline_at: float = 0.0
    timer: Optional[asyncio.Task] = None
    settled: bool = False
    pending_bets: int = 0
    bets_done: asyncio.Event = field(default_factory=asyncio.Event)


@dataclass
class GameSession:
    group: str
    round: Round
    created_at: float
    closed: bool = False


@dataclass
class Outcome:
    """dispatch 的结果；consume=False 时调用方应返回无改动 rewrite。"""

    consume: bool
    pin: Optional[bool] = None
    state: Optional[str] = None


async def _noop_unpin() -> None:
    return None


@dataclass
class EngineHooks:
    """引擎对外的副作用接口，便于测试中替换。"""

    send_text: Callable[[str, str, str], Awaitable]
    wallet: object
    unpin_app: Callable[[], Awaitable] = _noop_unpin
    randint: Callable[[int, int], int] = random.randint
    now: Callable[[], float] = time.time
    logger: logging.Logger = field(
        default_factory=lambda: logging.getLogger("disbo.engine")
    )


class DiceEngine:
    def __init__(self, config: GameConfig, hooks: EngineHooks) -> None:
        self.config = config
        self.hooks = hooks
        self._game: Optional[GameSession] = None
        self._bet_tasks: set = set()
        self._lock = asyncio.Lock()

    # ---------- 查询 ----------

    @property
    def has_game(self) -> bool:
        return self._game is not None

    async def close(self) -> None:
        """停止定时器并丢弃内存中的对局（进程退出或测试收尾用）。"""
        async with self._lock:
            if self._game is not None:
                self._cancel_round_timer_locked(self._game)
                self._game.closed = True
                self._game = None

    async def shutdown(self) -> None:
        """优雅退出：退还本轮未开奖本金后停止定时器并撤销置顶。"""
        async with self._lock:
            if self._game is not None:
                await self._end_game_locked("shutdown", send_message=False)
                await self.hooks.unpin_app()

    # ---------- 消息入口 ----------

    async def dispatch(self, text: str, sender: str, group: str, *,
                       pinned: bool = False, dispatch_id: str = "",
                       recover: bool = False) -> Outcome:
        """按优先级处理一条群消息，返回决策结果。

        游戏进行中的 consume 显式续期置顶：网关对不带 pin 的 consume
        不续期，不显式续期会在 pin_hold_seconds 后失去优先询问权。

        下注走锁外快路径：钱包调用可能超过网关 offer 超时，决策必须
        立刻返回，扣款与确认交给后台任务。
        """
        parsed = parse_bet(text)
        if parsed is not None:
            outcome = self._try_start_bet(
                group, sender, parsed, dispatch_id
            )
            if outcome is not None:
                return outcome
        async with self._lock:
            outcome = await self._dispatch(
                text, sender, group, pinned=pinned,
                dispatch_id=dispatch_id, recover=recover,
            )
            if (
                outcome.consume
                and outcome.pin is None
                and self._game is not None
            ):
                outcome.pin = True
            return outcome

    def _try_start_bet(self, group: str, sender: str,
                       parsed: tuple[str, int],
                       dispatch_id: str) -> Optional[Outcome]:
        """下注快路径：只做内存校验并排后台任务，不碰钱包、不抢锁。"""
        game = self._game
        if game is None or not sender:
            return None
        if normalize_group(game.group) != normalize_group(group):
            return None
        side, amount = parsed
        if not self.config.min_bet <= amount <= self.config.max_bet:
            return None
        self._schedule_bet(
            game, game.round, sender, side, amount, dispatch_id
        )
        return Outcome(consume=True, pin=True)

    def _schedule_bet(self, game: GameSession, round_: Round, sender: str,
                      side: str, amount: int, dispatch_id: str) -> None:
        round_.pending_bets += 1
        round_.bets_done.clear()
        task = asyncio.create_task(
            self._process_bet(
                game, round_, sender, side, amount, dispatch_id
            )
        )
        self._bet_tasks.add(task)
        task.add_done_callback(self._bet_tasks.discard)

    async def _dispatch(self, text: str, sender: str, group: str, *,
                        pinned: bool, dispatch_id: str,
                        recover: bool) -> Outcome:
        command = normalize_text(text)

        if self._game is not None and (
            normalize_group(self._game.group) != normalize_group(group)
        ):
            self.hooks.logger.info(
                "会话已切换，结束旧局 old=%s new=%s",
                self._game.group,
                group,
            )
            await self._end_game_locked("chat_change", send_message=False)

        if command == CMD_START:
            return await self._start_locked(group, dispatch_id)

        if command == CMD_END:
            return await self._end_command_locked(group, dispatch_id)

        if self._game is None and recover and pinned:
            await self._rebuild_locked(group, dispatch_id)

        if command == CMD_HELP:
            await self._send(group, msg.m_help(
                self.config.bet_window_seconds,
                self.config.min_bet,
                self.config.max_bet,
            ), dispatch_id)
            return Outcome(consume=True)

        parsed = parse_bet(text)
        if parsed is not None:
            return await self._bet_locked(
                group, sender, parsed, dispatch_id
            )

        return Outcome(consume=False)

    # ---------- 开局 / 恢复 ----------

    async def _start_locked(self, group: str, dispatch_id: str = "") -> Outcome:
        if self._game is not None:
            await self._send(
                group, msg.m_start_dup(self._game.round.number), dispatch_id
            )
            return Outcome(consume=True, pin=True, state=STATE_BETTING)
        self._game = GameSession(
            group=group,
            round=self._new_round(1),
            created_at=self.hooks.now(),
        )
        self._start_round_timer_locked()
        await self._send(
            group,
            msg.m_start_ok(
                self.config.bet_window_seconds,
                self.config.min_bet,
                self.config.max_bet,
            ),
            dispatch_id,
        )
        self.hooks.logger.info("游戏开始 group=%s", group)
        return Outcome(consume=True, pin=True, state=STATE_BETTING)

    async def _rebuild_locked(self, group: str, dispatch_id: str = "") -> None:
        """网关仍置顶但本地没有对局：重建并开一轮新投注。"""
        self._game = GameSession(
            group=group,
            round=self._new_round(1),
            created_at=self.hooks.now(),
        )
        self._start_round_timer_locked()
        await self._send(
            group,
            msg.m_recovered(
                self._game.round.number,
                self.config.bet_window_seconds,
                self.config.min_bet,
                self.config.max_bet,
            ),
            dispatch_id,
        )
        self.hooks.logger.info("重启后重建游戏 group=%s", group)

    def _new_round(self, number: int) -> Round:
        round_ = Round(
            round_id=uuid.uuid4().hex,
            number=number,
            deadline_at=self.hooks.now() + self.config.bet_window_seconds,
        )
        round_.bets_done.set()
        return round_

    def _extend_deadline_if_late_locked(self, game: GameSession) -> bool:
        """最后 N 秒内下注时，把开奖倒计时重置为 N 秒。"""
        grace = self.config.late_bet_grace_seconds
        if grace <= 0:
            return False
        now = self.hooks.now()
        if game.round.deadline_at - now >= grace:
            return False
        game.round.deadline_at = now + grace
        self._start_round_timer_locked(delay=grace)
        self.hooks.logger.info(
            "最后时刻下注，重置开奖倒计时 group=%s round=%s grace=%s",
            game.group, game.round.number, grace,
        )
        return True

    # ---------- 下注 ----------

    async def _bet_locked(self, group: str, sender: str,
                          parsed: tuple[str, int],
                          dispatch_id: str) -> Outcome:
        game = self._game
        if game is None:
            await self._send(group, msg.m_no_game(), dispatch_id)
            return Outcome(consume=True)
        if not sender:
            await self._send(group, msg.m_unknown_sender(), dispatch_id)
            return Outcome(consume=True)

        side, amount = parsed
        if not self.config.min_bet <= amount <= self.config.max_bet:
            await self._send(
                group,
                msg.m_bet_invalid(self.config.min_bet, self.config.max_bet),
                dispatch_id,
            )
            return Outcome(consume=True)

        # 快路径未命中（恢复对局后首次下注等），这里只做轻量校验并排后台任务。
        self._schedule_bet(
            game, game.round, sender, side, amount, dispatch_id
        )
        return Outcome(consume=True)

    async def _process_bet(self, game: GameSession, round_: Round,
                           sender: str, side: str, amount: int,
                           dispatch_id: str) -> None:
        async with self._lock:
            try:
                if (self._game is not game or game.closed
                        or game.round is not round_ or round_.settled):
                    self.hooks.logger.info(
                        "本轮已结束，下注未生效 group=%s player=%s",
                        game.group, sender,
                    )
                    await self._send(
                        game.group, msg.m_round_closed(), dispatch_id
                    )
                    return

                old = round_.bets.get(sender)
                if (old is not None and old.side == side
                        and old.amount == amount):
                    await self._send(
                        game.group,
                        msg.m_bet_unchanged(sender, side, amount),
                        dispatch_id,
                    )
                    return

                delta = amount - (old.amount if old is not None else 0)
                key = f"disbo:bet:{dispatch_id or uuid.uuid4().hex[:16]}"

                if delta > 0:
                    try:
                        await self.hooks.wallet.debit(
                            game.group, sender, delta, key
                        )
                    except InsufficientCoins:
                        balance = await self._safe_balance(
                            game.group, sender
                        )
                        await self._send(
                            game.group,
                            msg.m_bet_insufficient(sender, amount, balance),
                            dispatch_id,
                        )
                        return
                    except DatabaseError as exc:
                        self.hooks.logger.warning(
                            "扣款失败 group=%s player=%s error=%s",
                            game.group, sender, exc,
                        )
                        await self._send(
                            game.group, msg.m_wallet_unavailable(), dispatch_id
                        )
                        return
                elif delta < 0:
                    try:
                        await self.hooks.wallet.credit(
                            game.group, sender, -delta, "dice_refund", key
                        )
                    except DatabaseError as exc:
                        self.hooks.logger.warning(
                            "退还旧注失败 group=%s player=%s error=%s",
                            game.group, sender, exc,
                        )
                        await self._send(
                            game.group, msg.m_wallet_unavailable(), dispatch_id
                        )
                        return

                round_.bets[sender] = Bet(
                    player=sender,
                    side=side,
                    amount=amount,
                    dispatch_id=dispatch_id,
                    updated_at=self.hooks.now(),
                )
                extended = self._extend_deadline_if_late_locked(game)
                if old is None:
                    text = msg.m_bet_ok(sender, side, amount)
                else:
                    text = msg.m_bet_changed(sender, side, amount)
                if extended:
                    text += "\n" + msg.m_bet_extended(
                        self.config.late_bet_grace_seconds
                    )
                await self._send(game.group, text, dispatch_id)
                self.hooks.logger.info(
                    "下注 group=%s player=%s side=%s amount=%s round=%s "
                    "delta=%s",
                    game.group, sender, side, amount, round_.number, delta,
                )
            except Exception:
                self.hooks.logger.exception(
                    "处理下注异常 group=%s player=%s dispatch_id=%s",
                    game.group, sender, dispatch_id,
                )
            finally:
                round_.pending_bets = max(0, round_.pending_bets - 1)
                if round_.pending_bets == 0:
                    round_.bets_done.set()

    async def wait_idle(self) -> None:
        """等待后台下注处理完成（测试与优雅退出用）。"""
        while True:
            pending = [task for task in self._bet_tasks if not task.done()]
            if not pending:
                return
            await asyncio.gather(*pending, return_exceptions=True)

    async def _safe_balance(self, group: str, player: str) -> Optional[int]:
        try:
            return await self.hooks.wallet.balance(group, player)
        except DatabaseError:
            return None

    # ---------- 结束 ----------

    async def _end_command_locked(self, group: str,
                                  dispatch_id: str = "") -> Outcome:
        if self._game is None:
            await self._send(group, msg.m_no_game(), dispatch_id)
            return Outcome(consume=True)
        await self._end_game_locked(
            "force", send_message=True, dispatch_id=dispatch_id
        )
        return Outcome(consume=True, pin=False, state=STATE_IDLE)

    async def _end_game_locked(self, reason: str,
                               send_message: bool,
                               dispatch_id: str = "") -> None:
        game = self._game
        if game is None:
            return
        self._cancel_round_timer_locked(game)
        game.closed = True

        bets = list(game.round.bets.values())
        failed = 0
        for bet in bets:
            key = (
                f"disbo:end:{game.round.round_id}:"
                f"{short_key_part(bet.player)}"
            )
            try:
                await self.hooks.wallet.credit(
                    game.group, bet.player, bet.amount,
                    "dice_end_refund", key,
                )
            except DatabaseError as exc:
                failed += 1
                self.hooks.logger.error(
                    "退还本金失败 group=%s player=%s amount=%s error=%s",
                    game.group, bet.player, bet.amount, exc,
                )

        self._game = None
        if send_message:
            refunded = len(bets) - failed
            if reason == "pin_expired":
                text = msg.m_end_interrupted(refunded, failed)
            else:
                text = msg.m_end_ok(refunded, failed)
            await self._send(game.group, text, dispatch_id)
        self.hooks.logger.info(
            "游戏结束 group=%s reason=%s bets=%s refund_failed=%s",
            game.group, reason, len(bets), failed,
        )

    async def handle_chat_change(self, chat_title: str) -> None:
        """上游切换会话：结束旧局并退款，不向新会话发消息。"""
        async with self._lock:
            game = self._game
            if game is None:
                return
            if normalize_group(game.group) == normalize_group(chat_title):
                return
            self.hooks.logger.info(
                "聊天标题变化，结束旧局 old=%s new=%s",
                game.group, chat_title,
            )
            await self._end_game_locked("chat_change", send_message=False)
            await self.hooks.unpin_app()

    async def handle_pin_expired(self) -> None:
        """置顶到期兜底：清理对局、退还本金并通知群里。"""
        async with self._lock:
            if self._game is None:
                return
            self.hooks.logger.warning(
                "置顶到期，清理游戏 group=%s", self._game.group
            )
            await self._end_game_locked("pin_expired", send_message=True)

    # ---------- 开奖 ----------

    def _start_round_timer_locked(self, delay: Optional[float] = None) -> None:
        game = self._game
        if game is None:
            return
        self._cancel_round_timer_locked(game)
        round_id = game.round.round_id
        wait = self.config.bet_window_seconds if delay is None else delay

        async def runner() -> None:
            try:
                await asyncio.sleep(wait)
                if game.round.round_id != round_id:
                    return
                if game.round.timer is asyncio.current_task():
                    game.round.timer = None
                await self._settle(round_id)
            except asyncio.CancelledError:
                raise
            except Exception:
                self.hooks.logger.exception(
                    "开奖异常 round_id=%s", round_id
                )

        game.round.timer = asyncio.get_running_loop().create_task(runner())

    def _cancel_round_timer_locked(self, game: GameSession) -> None:
        timer = game.round.timer
        game.round.timer = None
        if timer is not None:
            timer.cancel()

    async def _settle(self, round_id: str) -> None:
        while True:
            game = self._game
            if game is None or game.round.round_id != round_id:
                return
            # 开奖前等本轮所有后台下注落账，避免慢钱包导致漏结算。
            await game.round.bets_done.wait()
            async with self._lock:
                game = self._game
                if game is None or game.round.round_id != round_id:
                    return
                if game.round.pending_bets > 0:
                    continue
                await self._settle_locked(round_id)
                return

    async def _settle_locked(self, round_id: str) -> None:
        game = self._game
        if game is None or game.closed:
            return
        round_ = game.round
        if round_.round_id != round_id or round_.settled:
            return
        self._cancel_round_timer_locked(game)
        round_.settled = True

        if not round_.bets:
            self._game = None
            await self._send(game.group, msg.m_no_bets_end())
            await self.hooks.unpin_app()
            self.hooks.logger.info(
                "无人下注，游戏结束 group=%s round=%s",
                game.group, round_.number,
            )
            return

        point = self.hooks.randint(1, 6)
        side = SIDE_BIG if point >= 4 else SIDE_SMALL
        lines = [msg.m_settle_head(
            round_.number, msg.FACES[point - 1], point, side
        )]

        for bet in list(round_.bets.values()):
            if bet.side == side:
                key = (
                    f"disbo:win:{round_.round_id}:"
                    f"{short_key_part(bet.player)}"
                )
                try:
                    await self.hooks.wallet.credit(
                        game.group, bet.player, bet.amount * 2,
                        "dice_win", key,
                    )
                    lines.append(
                        msg.m_settle_win(bet.player, bet.side, bet.amount)
                    )
                except DatabaseError as exc:
                    self.hooks.logger.error(
                        "发放奖金失败 group=%s player=%s error=%s",
                        game.group, bet.player, exc,
                    )
                    lines.append(msg.m_settle_payout_failed(bet.player))
            else:
                lines.append(
                    msg.m_settle_lose(bet.player, bet.side, bet.amount)
                )

        next_number = round_.number + 1
        text = (
            "\n".join(lines)
            + "\n\n"
            + msg.m_round_open(
                next_number,
                self.config.bet_window_seconds,
                self.config.min_bet,
                self.config.max_bet,
            )
        )
        game.round = self._new_round(next_number)
        self._start_round_timer_locked()
        await self._send(game.group, text)
        self.hooks.logger.info(
            "开奖完成 group=%s round=%s point=%s side=%s bets=%s",
            game.group, round_.number, point, side, len(round_.bets),
        )

    # ---------- 工具 ----------

    async def _send(self, group: str, text: str,
                    dispatch_id: str = "") -> None:
        await self.hooks.send_text(group, text, dispatch_id)
