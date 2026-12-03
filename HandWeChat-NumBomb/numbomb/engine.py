# -*- coding: utf-8 -*-
"""数字炸弹游戏状态机。

以群为隔离键维护 GameState，处理指令、报数、超时与统一结束流程。
游戏判断只依赖本地保存的 bomb，游戏结束前不向群内泄露炸弹。
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Optional

from . import messages as msg
from .config import GameConfig, range_max_for

IDLE = "IDLE"
SIGNUP = "SIGNUP"
PLAYING = "PLAYING"

CMD_END = "结束数字炸弹"
CMD_START = "启动数字炸弹"
CMD_JOIN = "报名"
CMD_QUIT = "取消报名"
CMD_BEGIN = "开始"
CMD_BAOSHU = "报数"
CMD_HELP = "帮助"


@dataclass
class Player:
    user_id: str
    nickname: str
    joined_at: float


@dataclass
class GameState:
    group_id: str
    status: str = IDLE
    # dict 保持插入顺序，即报名顺序
    players: dict = field(default_factory=dict)
    order: list = field(default_factory=list)
    current_index: int = 0
    round_seq: int = 0
    low: Optional[int] = None
    high: Optional[int] = None
    bomb: Optional[int] = None
    last_action_at: float = 0.0
    reminded: bool = False
    pinned: bool = False
    turn_token: int = 0
    timers: dict = field(default_factory=dict)

    def reset(self) -> None:
        """清空一局游戏的全部数据，状态回到 IDLE。"""
        self.status = IDLE
        self.players = {}
        self.order = []
        self.current_index = 0
        self.round_seq = 0
        self.low = None
        self.high = None
        self.bomb = None
        self.reminded = False
        self.turn_token += 1

    @property
    def current_user_id(self) -> Optional[str]:
        if self.status != PLAYING or not self.order:
            return None
        return self.order[self.current_index]

    @property
    def current_nickname(self) -> Optional[str]:
        user_id = self.current_user_id
        if user_id is None:
            return None
        player = self.players.get(user_id)
        return player.nickname if player else user_id


@dataclass
class Outcome:
    """dispatch 的结果；consume=False 时调用方应返回无改动 rewrite。"""

    consume: bool
    pin: Optional[bool] = None
    state: Optional[str] = None


@dataclass
class EngineHooks:
    """引擎对外的副作用接口，便于在测试中替换。

    send_text: 发送一条文本到群（经网关代发）。
    pin_app:   尝试置顶本应用，返回是否成功（协议无同步回执，实现层只能校验连接状态）。
    unpin_app: 尝试取消置顶（offer 驱动的结束通过 decision pin=false 落实，定时器驱动的结束只能依赖 TTL）。
    """

    send_text: Callable[[str, str, str], Awaitable]
    pin_app: Callable[[str], Awaitable]
    unpin_app: Callable[[str], Awaitable]
    randint: Callable[[int, int], int] = random.randint
    choice: Callable = random.choice
    now: Callable[[], float] = time.time
    logger: logging.Logger = field(
        default_factory=lambda: logging.getLogger("numbomb.engine")
    )


def parse_number(text: str, allow_baosu_prefix: bool):
    """解析报数消息。

    返回整数表示有效报数；返回 None 表示与本游戏无关的消息；
    返回 "invalid" 表示是报数意图但解析失败（如 “报数 abc”）。
    """
    stripped = text.strip()
    if stripped.isdigit():
        return int(stripped)
    if allow_baosu_prefix and stripped.startswith(CMD_BAOSHU):
        rest = stripped[len(CMD_BAOSHU):].strip()
        if rest.isdigit():
            return int(rest)
        return "invalid"
    return None


class GameEngine:
    def __init__(self, config: GameConfig, hooks: EngineHooks) -> None:
        self.config = config
        self.hooks = hooks
        self._states: dict = {}

    # ---------- 状态访问 ----------

    def get_state(self, group_id: str) -> GameState:
        state = self._states.get(group_id)
        if state is None:
            state = GameState(group_id=group_id)
            self._states[group_id] = state
        return state

    def active_group_ids(self) -> list:
        return [
            gid
            for gid, st in self._states.items()
            if st.status in (SIGNUP, PLAYING)
        ]

    # ---------- 指令入口 ----------

    async def dispatch(self, group_id: str, text: str, sender: str,
                       dispatch_id: str = "") -> Outcome:
        """按优先级处理一条群消息，返回决策结果。

        游戏进行中（SIGNUP/PLAYING）的 consume 一律显式续期置顶：实测网关
        对不带 pin 字段的 consume 不续期（与接入指南"consume → 续期"的描述
        不符），不显式续期时长局会在 pin_hold_seconds 后失去优先询问权。
        """
        state = self.get_state(group_id)
        outcome = await self._dispatch(group_id, text, sender, dispatch_id)
        if outcome.consume and outcome.pin is None and state.status != IDLE:
            outcome.pin = True
        return outcome

    async def _dispatch(self, group_id: str, text: str, sender: str,
                        dispatch_id: str = "") -> Outcome:
        stripped = (text or "").strip()
        state = self.get_state(group_id)

        # 优先级 1：强制结束（任意状态）
        if stripped == CMD_END:
            return await self.force_end(group_id, dispatch_id)
        # 优先级 2：启动
        if stripped == CMD_START:
            return await self.start(group_id, dispatch_id)

        if state.status == IDLE:
            # IDLE 下报名/取消报名/开始/纯数字一律忽略
            return Outcome(consume=False)

        # 优先级 3~5：报名类指令（游戏中）
        if stripped == CMD_JOIN:
            if state.status == SIGNUP:
                return await self.join(group_id, sender, dispatch_id)
            await self._send(
                group_id, msg.m_cannot_signup_started(), dispatch_id
            )
            return Outcome(consume=True, state=state.status)
        if stripped == CMD_QUIT:
            if state.status == SIGNUP:
                return await self.quit(group_id, sender, dispatch_id)
            await self._send(
                group_id, msg.m_cannot_signup_started(), dispatch_id
            )
            return Outcome(consume=True, state=state.status)
        if stripped == CMD_BEGIN:
            if state.status == SIGNUP:
                return await self.begin(group_id, dispatch_id)
            await self._send(
                group_id, msg.m_begin_wrong_phase(), dispatch_id
            )
            return Outcome(consume=True, state=state.status)

        # 查询指令：帮助（仅游戏过程中生效，不刷新超时）
        if stripped == CMD_HELP:
            await self._send(
                group_id, self._help_text(state), dispatch_id
            )
            return Outcome(consume=True, state=state.status)

        # 优先级 6：报数
        number = parse_number(stripped, self.config.allow_baosu_prefix)
        if state.status == PLAYING and isinstance(number, int):
            return await self.guess(group_id, sender, number, dispatch_id)
        if state.status == PLAYING and number == "invalid":
            await self._send(
                group_id, msg.m_parse_fail(state.low, state.high), dispatch_id
            )
            return Outcome(consume=True, state=state.status)
        # SIGNUP 下的纯数字、以及其余无关消息：不响应
        return Outcome(consume=False)

    # ---------- 启动 ----------

    async def start(self, group_id: str, dispatch_id: str = "") -> Outcome:
        state = self.get_state(group_id)
        if state.status != IDLE:
            await self._send(group_id, msg.m_start_dup(), dispatch_id)
            return Outcome(consume=True, state=state.status)

        self.hooks.logger.info("收到启动指令 group=%s，尝试置顶", group_id)
        pinned = await self.hooks.pin_app(group_id)
        if not pinned:
            self.hooks.logger.error("置顶失败，不进入报名阶段 group=%s", group_id)
            await self._send(group_id, msg.m_pin_fail(), dispatch_id)
            return Outcome(consume=True, state=IDLE)

        state.reset()
        state.status = SIGNUP
        state.pinned = True
        state.last_action_at = self.hooks.now()
        self._start_timer(
            state,
            "signup",
            self.config.signup_timeout_seconds,
            lambda: self._on_signup_timeout(group_id),
        )
        self._refresh_idle_timer(group_id)
        await self._send(group_id, msg.m_start_ok(), dispatch_id)
        self.hooks.logger.info("报名阶段开始 group=%s", group_id)
        return Outcome(consume=True, pin=True, state=SIGNUP)

    # ---------- 强制结束 ----------

    async def force_end(self, group_id: str, dispatch_id: str = "") -> Outcome:
        state = self.get_state(group_id)
        if state.status == IDLE:
            await self._send(group_id, msg.m_no_game(), dispatch_id)
            return Outcome(consume=True, state=IDLE)
        await self.end_game(group_id, "force", dispatch_id)
        return Outcome(consume=True, pin=False, state=IDLE)

    # ---------- 报名 ----------

    async def join(self, group_id: str, sender: str,
                   dispatch_id: str = "") -> Outcome:
        state = self.get_state(group_id)
        if sender in state.players:
            await self._send(
                group_id, msg.m_join_dup(len(state.players)), dispatch_id
            )
            return Outcome(consume=True, state=SIGNUP)
        state.players[sender] = Player(
            user_id=sender, nickname=sender, joined_at=self.hooks.now()
        )
        state.last_action_at = self.hooks.now()
        self._start_timer(
            state,
            "signup",
            self.config.signup_timeout_seconds,
            lambda: self._on_signup_timeout(group_id),
        )
        self._refresh_idle_timer(group_id)
        await self._send(
            group_id, msg.m_join_ok(sender, len(state.players)), dispatch_id
        )
        self.hooks.logger.info(
            "报名成功 group=%s user=%s count=%s", group_id, sender, len(state.players)
        )
        return Outcome(consume=True, state=SIGNUP)

    async def quit(self, group_id: str, sender: str,
                   dispatch_id: str = "") -> Outcome:
        state = self.get_state(group_id)
        if sender not in state.players:
            await self._send(group_id, msg.m_cancel_missing(), dispatch_id)
            return Outcome(consume=True, state=SIGNUP)
        del state.players[sender]
        state.last_action_at = self.hooks.now()
        self._start_timer(
            state,
            "signup",
            self.config.signup_timeout_seconds,
            lambda: self._on_signup_timeout(group_id),
        )
        self._refresh_idle_timer(group_id)
        await self._send(
            group_id, msg.m_cancel_ok(sender, len(state.players)), dispatch_id
        )
        self.hooks.logger.info(
            "取消报名 group=%s user=%s count=%s", group_id, sender, len(state.players)
        )
        return Outcome(consume=True, state=SIGNUP)

    # ---------- 开始 ----------

    async def begin(self, group_id: str, dispatch_id: str = "") -> Outcome:
        state = self.get_state(group_id)
        count = len(state.players)
        if count < self.config.min_players:
            await self._send(
                group_id,
                msg.m_begin_not_enough(self.config.min_players),
                dispatch_id,
            )
            return Outcome(consume=True, state=SIGNUP)

        range_max = range_max_for(self.config, count)
        state.order = list(state.players.keys())
        state.low = 0
        state.high = range_max
        state.bomb = self.hooks.randint(0, range_max)
        state.current_index = 0
        state.round_seq = 1
        state.status = PLAYING
        state.reminded = False
        state.turn_token += 1
        state.last_action_at = self.hooks.now()
        self._cancel_timer(state, "signup")
        self._start_turn_timer(group_id)
        self._refresh_idle_timer(group_id)
        nickname = state.current_nickname
        await self._send(
            group_id, msg.m_begin_ok(nickname, 1, range_max), dispatch_id
        )
        self.hooks.logger.info(
            "游戏开始 group=%s count=%s range=0~%s order=%s",
            group_id,
            count,
            range_max,
            state.order,
        )
        return Outcome(consume=True, state=PLAYING)

    # ---------- 报数 ----------

    async def guess(self, group_id: str, sender: str, x: int,
                    dispatch_id: str = "") -> Outcome:
        state = self.get_state(group_id)
        current_id = state.current_user_id
        current_nickname = state.current_nickname
        low, high = state.low, state.high

        if sender != current_id:
            await self._send(
                group_id,
                msg.m_not_your_turn(current_nickname, low, high),
                dispatch_id,
            )
            return Outcome(consume=True, state=PLAYING)

        if x < low or x > high:
            await self._send(
                group_id, msg.m_out_of_range(low, high), dispatch_id
            )
            return Outcome(consume=True, state=PLAYING)

        if x == state.bomb:
            return await self._settle_bomb(
                group_id, sender, x, dispatch_id
            )

        if x < state.bomb:
            state.low = x + 1
            text = msg.m_smaller(sender, x, state.low, state.high)
        else:
            state.high = x - 1
            text = msg.m_bigger(sender, x, state.low, state.high)

        # 轮转到下一位
        state.current_index = (state.current_index + 1) % len(state.order)
        state.round_seq += 1
        state.reminded = False
        state.turn_token += 1
        state.last_action_at = self.hooks.now()
        self._start_turn_timer(group_id)
        self._refresh_idle_timer(group_id)

        # low <= bomb <= high 恒成立，范围收缩到只剩一个数时该数必为炸弹：
        # 下一位玩家只能报中，直接自动判负
        if state.low == state.high:
            return await self._auto_bomb_next(group_id, sender, dispatch_id)

        next_nickname = state.current_nickname
        text += "\n" + msg.m_next_turn(
            next_nickname, state.current_index + 1, state.low, state.high
        )
        await self._send(group_id, text, dispatch_id)
        self.hooks.logger.debug(
            "报数 group=%s user=%s x=%s range=%s~%s next=%s",
            group_id,
            sender,
            x,
            state.low,
            state.high,
            next_nickname,
        )
        return Outcome(consume=True, state=PLAYING)

    def _help_text(self, state: GameState) -> str:
        players = [p.nickname for p in state.players.values()]
        if state.status == SIGNUP:
            return msg.m_help_signup(players, self.config.min_players)
        return msg.m_help_playing(
            players,
            state.current_nickname,
            state.current_index + 1,
            state.low,
            state.high,
        )

    async def _auto_bomb_next(self, group_id: str, killer: str,
                              dispatch_id: str = "") -> Outcome:
        """当前玩家报数后范围只剩炸弹，下一位玩家自动判负。"""
        state = self.get_state(group_id)
        victim = state.current_nickname
        self._cancel_timer(state, "turn")
        penalty = self.hooks.choice(self.config.penalties)
        await self._send(
            group_id,
            msg.m_auto_bomb(victim, killer) + "\n" + msg.m_penalty(victim, penalty),
            dispatch_id,
        )
        await self._send(group_id, msg.m_new_game_hint(), dispatch_id)
        await self.end_game(group_id, "bomb", dispatch_id)
        self.hooks.logger.info(
            "自动判负 group=%s victim=%s killer=%s", group_id, victim, killer
        )
        return Outcome(consume=True, pin=False, state=IDLE)

    async def _settle_bomb(self, group_id: str, sender: str, x: int,
                           dispatch_id: str = "") -> Outcome:
        """中雷结算：公布炸弹、发惩罚、统一结束。"""
        state = self.get_state(group_id)
        bomb = state.bomb
        self._cancel_timer(state, "turn")
        penalty = self.hooks.choice(self.config.penalties)
        await self._send(
            group_id,
            msg.m_bomb_hit(sender, x, bomb) + "\n" + msg.m_penalty(sender, penalty),
            dispatch_id,
        )
        await self._send(group_id, msg.m_new_game_hint(), dispatch_id)
        await self.end_game(group_id, "bomb", dispatch_id)
        return Outcome(consume=True, pin=False, state=IDLE)

    # ---------- 统一结束 ----------

    async def end_game(self, group_id: str, reason: str,
                       dispatch_id: str = "") -> None:
        """任何结束原因都必须走这里：取消定时器 -> unpin -> 清状态 -> 提示 -> 日志。"""
        state = self._states.get(group_id)
        if state is None or state.status == IDLE:
            return
        self._cancel_all_timers(state)

        bomb = state.bomb
        loser = state.current_nickname
        players = [p.nickname for p in state.players.values()]
        state.pinned = False
        state.reset()

        await self.hooks.unpin_app(group_id)

        text = self._end_message(reason, loser, bomb)
        if text:
            await self._send(group_id, text, dispatch_id)

        self.hooks.logger.info(
            "游戏结束 group=%s reason=%s bomb=%s players=%s",
            group_id,
            reason,
            bomb,
            players,
        )

    @staticmethod
    def _end_message(reason: str, loser, bomb) -> Optional[str]:
        if reason == "force":
            return msg.m_force_end()
        if reason == "timeout_signup":
            return msg.m_signup_timeout()
        if reason == "idle_timeout":
            return msg.m_idle_timeout()
        # bomb / timeout_kick_last：结束提示由结算消息或踢出消息承担
        return None

    # ---------- 超时 ----------

    async def _on_signup_timeout(self, group_id: str) -> None:
        state = self._states.get(group_id)
        if state is None or state.status != SIGNUP:
            return
        self.hooks.logger.info("报名超时 group=%s", group_id)
        await self.end_game(group_id, "timeout_signup")

    def _start_turn_timer(self, group_id: str) -> None:
        state = self.get_state(group_id)
        state.turn_token += 1
        token = state.turn_token
        self._start_timer(
            state,
            "turn",
            self.config.turn_timeout_seconds,
            lambda: self._turn_watch(group_id, token),
        )

    async def _turn_watch(self, group_id: str, token: int) -> None:
        """当前玩家报数超时链：runner 已等待 T_turn，这里发送提醒，
        再等 T_remind 后仍未报数则判负。"""
        try:
            state = self._states.get(group_id)
            if state is None or state.status != PLAYING or state.turn_token != token:
                return
            await self._send(
                group_id,
                msg.m_turn_remind(state.current_nickname, state.low, state.high),
            )
            state.reminded = True
            self.hooks.logger.info(
                "报数超时提醒 group=%s user=%s", group_id, state.current_nickname
            )
            await asyncio.sleep(self.config.turn_remind_seconds)
            state = self._states.get(group_id)
            if state is None or state.status != PLAYING or state.turn_token != token:
                return
            self.hooks.logger.info(
                "报数超时踢出 group=%s user=%s", group_id, state.current_nickname
            )
            await self._kick_current(group_id)
        except asyncio.CancelledError:
            raise

    async def _kick_current(self, group_id: str) -> None:
        """报数超时踢出：移除当前玩家，轮转到下一位继续；仅剩 1 人则结束。"""
        state = self._states.get(group_id)
        if state is None or state.status != PLAYING:
            return
        user_id = state.current_user_id
        nickname = state.current_nickname
        self._cancel_timer(state, "turn")
        del state.players[user_id]
        state.order.pop(state.current_index)
        self.hooks.logger.info(
            "玩家被踢出 group=%s user=%s remaining=%s",
            group_id,
            nickname,
            len(state.order),
        )
        if len(state.order) <= 1:
            await self._send(group_id, msg.m_kicked_last(nickname))
            await self.end_game(group_id, "timeout_kick_last")
            return
        # 被踢的是当前位，下一位顺延到 current_index（末位被踢则回到第 1 位）
        state.current_index %= len(state.order)
        state.reminded = False
        state.last_action_at = self.hooks.now()
        self._start_turn_timer(group_id)
        self._refresh_idle_timer(group_id)
        await self._send(
            group_id,
            msg.m_kicked_timeout(
                nickname,
                state.current_nickname,
                state.current_index + 1,
                state.low,
                state.high,
            ),
        )

    def _refresh_idle_timer(self, group_id: str) -> None:
        state = self._states.get(group_id)
        if state is None or state.status == IDLE:
            return
        self._start_timer(
            state,
            "idle",
            self.config.idle_timeout_seconds,
            lambda: self._on_idle_timeout(group_id),
        )

    async def _on_idle_timeout(self, group_id: str) -> None:
        state = self._states.get(group_id)
        if state is None or state.status == IDLE:
            return
        self.hooks.logger.info("全局空闲超时 group=%s", group_id)
        await self.end_game(group_id, "idle_timeout")

    # ---------- 定时器管理 ----------

    def _start_timer(self, state: GameState, key: str, delay: float, factory) -> None:
        self._cancel_timer(state, key)

        async def runner() -> None:
            try:
                await asyncio.sleep(delay)
                state.timers.pop(key, None)
                await factory()
            except asyncio.CancelledError:
                raise

        state.timers[key] = asyncio.get_running_loop().create_task(runner())

    def _cancel_timer(self, state: GameState, key: str) -> None:
        task = state.timers.pop(key, None)
        if task is not None:
            task.cancel()

    def _cancel_all_timers(self, state: GameState) -> None:
        for key in list(state.timers.keys()):
            self._cancel_timer(state, key)

    # ---------- 工具 ----------

    async def _send(self, group_id: str, text: str,
                    dispatch_id: str = "") -> None:
        await self.hooks.send_text(group_id, text, dispatch_id)
