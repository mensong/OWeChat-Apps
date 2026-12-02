# -*- coding: utf-8 -*-
"""群内会话：指令解析、置顶、回合计时与回复。"""

from __future__ import annotations

import asyncio
import logging
import random
import re
import threading
import unicodedata
from datetime import datetime
from typing import Optional

from handwechat_gateway_sdk import (
    ChatInfo,
    Decision,
    Offer,
    PinInfo,
    ResponseItem,
    SendResult,
)

from . import render
from .board import find_tiles
from .config import AppConfig
from .database import DatabaseClient, RewardError
from .engine import Engine, RuleError
from .models import (
    PHASE_FINISHED,
    PHASE_LOBBY,
    PHASE_PLAYING,
    GameState,
)
from .store import StateStore

LOG = logging.getLogger("monopoly.session")

START = {
    "开始大富翁",
    "大富翁开始",
    "新开大富翁",
    "来一局大富翁",
    "开一局大富翁",
    "大富翁",
}
START_GAME = {"开始游戏", "开局", "开始"}
JOIN = {"加入", "加", "报名", "参加", "我要玩"}
CANCEL = {"取消大富翁", "取消游戏", "取消"}
END_GAME = {"结束大富翁", "终止大富翁", "结束对局", "不玩了"}
ROLL = {"摇", "骰子", "般子", "掷骰子", "掷骰", "roll"}
BUY = {"买地", "买", "购买"}
DECLINE = {"不买", "放弃", "过"}
BUILD_PREFIXES = ("建房", "盖房", "盖楼")
ONE_CHAR_VERBS = {"建": "build", "押": "mortgage", "赎": "unmortgage", "契": "deed"}
MORTGAGE_PREFIXES = ("抵押",)
UNMORTGAGE_PREFIXES = ("赎回",)
BAIL = {"保释", "交保释金", "保释金", "保"}
JAIL_CARD = {"用出狱卡", "出狱卡", "卡"}
END_TURN = {"结束回合", "结束", "完"}
VIEW = {"查看", "状态", "棋盘", "看"}
ASSETS = {"资产", "我的资产", "资产表", "产"}
DEED_PREFIXES = ("地契", "看地契")
HELP = {"帮助", "指令", "玩法", "help", "帮"}

ACTION_COMMANDS = {
    "roll",
    "buy",
    "decline",
    "build",
    "mortgage",
    "unmortgage",
    "bail",
    "card",
    "end_turn",
}

COMMAND_TEXT_LIMIT = 1800
MAX_ITEMS = 20


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "")
    return re.sub(r"\s+", "", text)


def parse_command(text: str) -> tuple[str, str]:
    norm = normalize(text).strip("。，、！？!?.;；:：")
    if not norm:
        return "", ""
    if norm in END_GAME:
        return "end_game", ""
    if norm in START:
        return "start", ""
    if norm.startswith("开始大富翁") or norm.startswith("新开大富翁"):
        return "start", ""
    if norm in START_GAME:
        return "start_game", ""
    if norm in CANCEL:
        return "cancel", ""
    if norm in JOIN:
        return "join", ""
    if norm in ROLL:
        return "roll", ""
    if norm in DECLINE:
        return "decline", ""
    if norm in BUY:
        return "buy", ""
    if norm in BAIL:
        return "bail", ""
    if norm in JAIL_CARD:
        return "card", ""
    if norm in END_TURN:
        return "end_turn", ""
    if norm in VIEW:
        return "view", ""
    if norm in ASSETS:
        return "assets", ""
    if norm in HELP:
        return "help", ""
    if norm in ONE_CHAR_VERBS:
        return ONE_CHAR_VERBS[norm], ""
    for char, one_kind in ONE_CHAR_VERBS.items():
        if norm.startswith(char):
            arg = norm[1:]
            if find_tiles(arg):
                return one_kind, arg
    for prefix in BUILD_PREFIXES:
        if norm.startswith(prefix):
            return "build", norm[len(prefix):]
    for prefix in MORTGAGE_PREFIXES:
        if norm.startswith(prefix):
            return "mortgage", norm[len(prefix):]
    for prefix in UNMORTGAGE_PREFIXES:
        if norm.startswith(prefix):
            return "unmortgage", norm[len(prefix):]
    for prefix in DEED_PREFIXES:
        if norm.startswith(prefix):
            return "deed", norm[len(prefix):]
    if "大富翁" in norm:
        return "mention", ""
    return "", ""


class MonopolySession:
    def __init__(
        self,
        config: AppConfig,
        store: StateStore,
        *,
        logger: logging.Logger | None = None,
        rng: Optional[random.Random] = None,
    ) -> None:
        self.config = config
        self.store = store
        self.logger = logger or LOG
        self.rng = rng or random.SystemRandom()
        self.games: dict[str, GameState] = store.load()
        for state in self.games.values():
            state.paused = True
        self.client = None
        self._seen: dict[str, None] = {}
        self._versions: dict[str, int] = {title: 1 for title in self.games}
        self._image_cache: dict[str, tuple[int, bytes]] = {}
        self._board_seq = 0
        self._board_lock = asyncio.Lock()
        self._timer_task: Optional[asyncio.Task] = None
        self._timer_key: Optional[tuple] = None
        self._rewarded: set[str] = set()

    def attach(self, client) -> None:
        self.client = client

    def current_chat(self) -> str:
        return self._resolve_chat()

    # ---------------------------------------------------------------- 网关回调

    def on_offer(self, offer: Offer) -> Decision:
        dispatch = offer.dispatch_id or offer.offer_id
        if dispatch:
            if dispatch in self._seen:
                return Decision.rewrite()
            self._seen[dispatch] = None
            if len(self._seen) > 500:
                self._seen.pop(next(iter(self._seen)))

        content = normalize(offer.content)
        kind, arg = parse_command(offer.content)
        self.logger.info(
            "收到消息：%s | %s | pinned=%s",
            offer.sender,
            offer.content,
            offer.pinned,
        )
        chat = self._resolve_chat()
        state = self.games.get(chat) if chat else None
        if state is not None and state.phase == PHASE_FINISHED:
            self._reward_if_needed(state)
            self.games.pop(chat, None)
            self.store.save(self.games)
            state = None

        try:
            if state is None:
                return self._handle_idle(offer, chat, content, kind)
            if state.phase == PHASE_LOBBY:
                return self._handle_lobby(offer, state, offer.sender, kind)
            if state.phase == PHASE_PLAYING:
                return self._handle_playing(
                    offer, state, offer.sender, content, kind, arg
                )
        except RuleError as exc:
            lines = [str(exc)]
            if state is not None and state.phase == PHASE_PLAYING:
                prompt = self._prompt(state)
                if prompt:
                    lines.append(prompt)
            return self._consume(
                offer, lines, pin=state is not None,
                state_phase=state.phase if state is not None else None,
            )
        except Exception:
            self.logger.exception("处理消息失败")
        return Decision.rewrite()

    def on_connected(self, pin: Optional[PinInfo]) -> None:
        chat = self._resolve_chat()
        context = getattr(self.client, "context", None)
        self.logger.debug(
            "已连接网关：当前群=%s，pin=%s，微信在线=%s",
            chat or "未知",
            pin.app_id if pin else None,
            getattr(context, "online", None),
        )
        state = self.games.get(chat) if chat else None
        if pin is not None and pin.app_id == self.config.app_id:
            if state is not None and state.phase in (PHASE_LOBBY, PHASE_PLAYING):
                if state.paused:
                    state.paused = False
                    self._save(state)
                self.logger.info("恢复对局：%s", chat)
                self._ensure_timer(state)
                return
        changed = False
        for item in self.games.values():
            if item.phase == PHASE_PLAYING and not item.paused:
                item.paused = True
                changed = True
        if changed:
            self.store.save(self.games)
        self._cancel_timer()

    def on_pin_expired(self, pin: PinInfo) -> None:
        if pin.app_id != self.config.app_id:
            return
        self.logger.info("置顶到期：%s", pin.state)
        chat = self._resolve_chat()
        state = self.games.get(chat) if chat else None
        if state is None or state.phase != PHASE_PLAYING:
            playing = [
                (title, item)
                for title, item in self.games.items()
                if item.phase == PHASE_PLAYING
            ]
            if len(playing) == 1:
                chat, state = playing[0]
            else:
                return
        state.paused = True
        self._save(state)
        self._cancel_timer()
        self._spawn(
            self._send_text(
                chat,
                "置顶已到期，对局暂停。发送「继续大富翁」即可恢复。",
            )
        )

    def on_chat_changed(self, info: ChatInfo) -> None:
        self.logger.info("切换群聊：%s", info.chat_title)
        state = self.games.get(info.chat_title)
        if state is not None and state.phase == PHASE_PLAYING and not state.paused:
            self._ensure_timer(state)
        else:
            self._cancel_timer()

    def on_send_result(self, result: SendResult) -> None:
        if not result.ok and result.final:
            self.logger.warning(
                "发送失败：%s %s %s",
                result.request_id or result.dispatch_id,
                result.status,
                result.error,
            )

    def close(self) -> None:
        self._cancel_timer()

    # ---------------------------------------------------------------- 空闲

    def _handle_idle(
        self, offer: Offer, chat: str, content: str, kind: str
    ) -> Decision:
        if kind == "start":
            if not chat:
                return self._consume(
                    offer, ["无法识别当前群聊，请先在微信打开目标群"], pin=False
                )
            other = self._other_active(chat)
            if other is not None:
                title, _ = other
                return self._consume(
                    offer,
                    [f"另一局大富翁正在进行（{title}），请先结束它"],
                    pin=False,
                )
            return self._create_lobby(offer, chat)
        if kind in ("help", "mention", "view", "assets"):
            return self._consume(offer, [render.help_text()], pin=False)
        if kind in ("join", "start_game", "deed") or kind in ACTION_COMMANDS:
            return self._consume(
                offer, ["还没有对局，先发「开始大富翁」创建房间"], pin=False
            )
        if kind in ("end_game", "cancel"):
            return self._consume(
                offer, ["当前没有进行中的对局"], pin=False
            )
        if "大富翁" in content:
            return self._consume(offer, [render.help_text()], pin=False)
        return Decision.rewrite()

    def _create_lobby(self, offer: Offer, chat: str) -> Decision:
        state = GameState(
            chat_title=chat,
            host=offer.sender,
            created_at=datetime.now().astimezone().isoformat(timespec="seconds"),
        )
        engine = Engine(
            state,
            start_money=self.config.start_money,
            max_rounds=self.config.max_rounds,
            min_players=self.config.min_players,
            rng=self.rng,
        )
        lines = engine.add_player(offer.sender, self.config.max_players)
        self.games[chat] = state
        self._versions[chat] = 0
        self._image_cache.pop(chat, None)
        self._save(state)
        lines.append(render.lobby_text(state, self.config.max_players))
        return self._consume(
            offer, lines, pin=True, state_phase=PHASE_LOBBY,
            hold=self.config.hold_seconds,
        )

    # ---------------------------------------------------------------- 大厅

    def _handle_lobby(
        self, offer: Offer, state: GameState, sender: str, kind: str
    ) -> Decision:
        engine = Engine(
            state,
            start_money=self.config.start_money,
            max_rounds=self.config.max_rounds,
            min_players=self.config.min_players,
            rng=self.rng,
        )
        if kind == "join":
            lines = engine.add_player(sender, self.config.max_players)
            self._save(state)
            lines.append(render.lobby_names(state, self.config.max_players))
            return self._reply_lobby(offer, state, lines)
        if kind in ("start_game", "start"):
            if sender != state.host:
                raise RuleError("只有房主可以开始大富翁")
            if len(state.players) < self.config.min_players:
                raise RuleError(f"至少需要 {self.config.min_players} 位玩家")
            if not state.created_at:
                state.created_at = datetime.now().astimezone().isoformat(
                    timespec="seconds")
            lines = engine.start_game()
            self._save(state)
            self._ensure_timer(state)
            self._maybe_send_board(state)
            lines.append(render.status_text(state))
            prompt = self._prompt(state)
            if prompt:
                lines.append(prompt)
            return self._reply_lobby(offer, state, lines)
        if kind in ("cancel", "end_game"):
            if sender != state.host:
                raise RuleError("只有房主可以结束对局")
            self.games.pop(state.chat_title, None)
            self.store.save(self.games)
            self._cancel_timer()
            return self._consume(
                offer, [f"大富翁已取消（{state.chat_title}）"], pin=False
            )
        if kind == "help":
            return self._reply_lobby(offer, state, [render.help_text()])
        if kind in ("view", "assets", "mention"):
            return self._reply_lobby(offer, state, [render.status_text(state)])
        if kind in ("roll", "buy", "decline", "build", "mortgage", "unmortgage",
                    "bail", "card", "end_turn"):
            raise RuleError("对局还没开始，房主输入「开始大富翁」开局")
        return Decision.rewrite()

    def _reply_lobby(
        self, offer: Offer, state: GameState, lines: list[str]
    ) -> Decision:
        active = state.phase in (PHASE_LOBBY, PHASE_PLAYING)
        return self._consume(
            offer,
            lines,
            pin=active,
            state_phase=state.phase if active else None,
            hold=self.config.hold_seconds,
        )

    # ---------------------------------------------------------------- 对局

    def _handle_playing(
        self,
        offer: Offer,
        state: GameState,
        sender: str,
        content: str,
        kind: str,
        arg: str,
    ) -> Decision:
        resumed = False
        if state.paused and (kind or "大富翁" in content):
            state.paused = False
            self._save(state)
            self._ensure_timer(state)
            resumed = True
            if kind not in ACTION_COMMANDS and kind != "end_game":
                return self._reply_playing(
                    offer, state, ["对局已恢复"], board=True
                )

        if kind == "help":
            return self._reply_playing(offer, state, [render.help_text()])
        if kind == "view":
            return self._reply_playing(
                offer, state, [render.status_text(state)], board=True
            )
        if kind == "assets":
            engine = Engine(
                state,
                start_money=self.config.start_money,
                max_rounds=self.config.max_rounds,
                min_players=self.config.min_players,
                rng=self.rng,
            )
            return self._reply_playing(
                offer, state,
                [render.assets_text(state, sender, engine.net_worth(sender))],
            )
        if kind == "deed":
            if not arg:
                raise RuleError("用法：契 地块名")
            matches = [
                index
                for index in range(len(render.BOARD))
                if arg == str(index) or arg in render.tile(index).name
            ]
            if not matches:
                raise RuleError(f"没有找到「{arg}」")
            return self._reply_playing(
                offer, state, [render.deed_text(state, matches[0])]
            )
        if kind == "start":
            return self._reply_playing(
                offer, state, [render.status_text(state)]
            )
        if kind == "join":
            raise RuleError("对局已经开始，无法再加入")

        if kind not in ACTION_COMMANDS and kind != "end_game":
            return Decision.rewrite()

        player = state.player(sender)
        if player is None:
            raise RuleError("你不在本局")

        engine = Engine(
            state,
            start_money=self.config.start_money,
            max_rounds=self.config.max_rounds,
            min_players=self.config.min_players,
            rng=self.rng,
        )
        if kind == "end_game":
            lines = engine.finish(sender)
            if resumed:
                lines.insert(0, "对局已恢复")
            self._reward_if_needed(state)
            self._save(state)
            self._cancel_timer()
            self._maybe_send_board(state, allow_finished=True)
            return self._consume(
                offer, lines, pin=False, state_phase=None
            )
        if kind == "roll":
            lines = engine.roll(sender)
        elif kind == "buy":
            lines = engine.buy(sender)
        elif kind == "decline":
            lines = engine.decline(sender)
        elif kind == "build":
            lines = engine.build(sender, arg)
        elif kind == "mortgage":
            lines = engine.mortgage(sender, arg)
        elif kind == "unmortgage":
            lines = engine.unmortgage(sender, arg)
        elif kind == "bail":
            lines = engine.pay_bail(sender)
        elif kind == "card":
            lines = engine.use_jail_card(sender)
        else:
            lines = engine.end_turn(sender)

        if resumed:
            lines.insert(0, "对局已恢复")
        self._save(state)
        if state.phase == PHASE_PLAYING:
            self._ensure_timer(state, force=True)
        else:
            self._cancel_timer()
        if (
            state.phase == PHASE_FINISHED
            or state.pending is not None
            or kind in ("buy", "build")
            or any("破产" in line for line in lines)
        ):
            self._maybe_send_board(
                state, allow_finished=state.phase == PHASE_FINISHED
            )
        return self._reply_playing(
            offer, state, lines, board=False
        )

    def _reply_playing(
        self,
        offer: Offer,
        state: GameState,
        lines: list[str],
        *,
        board: bool = False,
    ) -> Decision:
        if state.phase == PHASE_FINISHED:
            self._reward_if_needed(state)
        if state.phase == PHASE_PLAYING:
            prompt = self._prompt(state)
            if prompt:
                lines.append(prompt)
        if board:
            self._maybe_send_board(state)
        active = state.phase == PHASE_PLAYING
        return self._consume(
            offer,
            lines,
            pin=active,
            state_phase=PHASE_PLAYING if active else None,
            hold=self.config.hold_seconds,
        )

    # ---------------------------------------------------------------- 回复

    def _consume(
        self,
        offer: Offer,
        lines: list[str],
        *,
        pin: Optional[bool],
        state_phase: Optional[str] = None,
        hold: Optional[float] = None,
    ) -> Decision:
        text = "\n".join(line for line in lines if line)
        items = [ResponseItem.keep(item.id) for item in offer.response]
        if len(items) >= MAX_ITEMS:
            items = items[:MAX_ITEMS - 1]
        room = max(1, MAX_ITEMS - len(items))
        for chunk in _chunks(text)[:room]:
            items.append(ResponseItem.new(text=chunk))
        kwargs: dict = {"response": items}
        if pin is not None:
            kwargs["pin"] = pin
        if pin and hold is not None:
            kwargs["hold_seconds"] = hold
        if state_phase:
            kwargs["state"] = state_phase
        self.logger.info(
            "回复：pin=%s state=%s | %s",
            pin,
            state_phase,
            text.replace("\n", " / ")[:300],
        )
        return Decision.consume(**kwargs)

    def _prompt(self, state: GameState) -> str:
        if state.phase != PHASE_PLAYING:
            return ""
        current = state.current_player
        if current is None:
            return ""
        text = f"你可以：{render.next_actions(state)}。"
        if self.config.mention_players:
            text = f"[@{current.name}] {text}"
        return text

    # ---------------------------------------------------------------- 计时

    def _ensure_timer(self, state: GameState, *, force: bool = False) -> None:
        if self.config.turn_timeout_seconds <= 0:
            return
        if state.phase != PHASE_PLAYING or state.paused:
            self._cancel_timer()
            return
        if len(state.players) <= 1:
            # 单人联调不做回合超时，避免自动跳过刷屏
            self._cancel_timer()
            return
        key = (state.chat_title, state.turn, state.round_no)
        if (
            not force
            and self._timer_key == key
            and self._timer_task is not None
            and not self._timer_task.done()
        ):
            return
        self._cancel_timer()
        if not self._has_loop():
            return
        self._timer_key = key
        self._timer_task = asyncio.create_task(
            self._turn_timer(state.chat_title, key)
        )

    async def _turn_timer(self, chat: str, key: tuple) -> None:
        try:
            timeout = float(self.config.turn_timeout_seconds)
            remind = float(self.config.remind_seconds)
            if 0 < remind < timeout:
                await asyncio.sleep(timeout - remind)
                if not self._timer_valid(chat, key):
                    return
                state = self.games.get(chat)
                current = state.current_player if state else None
                if current is not None:
                    text = (
                        f"[@{current.name}] 还有 {int(remind)} 秒，"
                        "超时将自动跳过"
                    )
                    prompt = self._prompt(state)
                    if prompt:
                        text += "\n" + prompt
                    await self._send_text(chat, text)
                await asyncio.sleep(remind)
            else:
                await asyncio.sleep(timeout)
            if not self._timer_valid(chat, key):
                return
            state = self.games.get(chat)
            engine = Engine(
                state,
                start_money=self.config.start_money,
                max_rounds=self.config.max_rounds,
                min_players=self.config.min_players,
                rng=self.rng,
            )
            lines = engine.force_end_turn()
            if not lines:
                return
            self._save(state)
            if state.phase == PHASE_FINISHED:
                self._reward_if_needed(state)
            self._timer_key = None
            self._timer_task = None
            if state.phase == PHASE_PLAYING:
                lines.append(self._prompt(state))
                self._ensure_timer(state)
            else:
                lines.append(render.finished_text(state))
                self._maybe_send_board(state, allow_finished=True)
            await self._send_text(chat, "\n".join(lines))
        except asyncio.CancelledError:
            raise
        except Exception:
            self.logger.exception("回合计时器异常")
        finally:
            if self._timer_key == key:
                self._timer_key = None
                self._timer_task = None

    def _timer_valid(self, chat: str, key: tuple) -> bool:
        if self._timer_key != key:
            return False
        state = self.games.get(chat)
        if state is None or state.phase != PHASE_PLAYING or state.paused:
            return False
        return (state.chat_title, state.turn, state.round_no) == key

    def _cancel_timer(self) -> None:
        task = self._timer_task
        self._timer_task = None
        self._timer_key = None
        if task is not None and not task.done():
            task.cancel()

    # ---------------------------------------------------------------- 发送

    async def _send_text(self, chat: str, text: str) -> None:
        if not text:
            return
        if not self._can_send(chat):
            return
        try:
            await self.client.send(text[:2000], request_id=_request_id("msg"))
        except Exception:
            self.logger.exception("主动发送失败")

    def _maybe_send_board(
        self, state: GameState, *, allow_finished: bool = False
    ) -> None:
        if not self.config.board_image:
            return
        if state.phase == PHASE_FINISHED and not allow_finished:
            return
        if not self._has_loop():
            return
        version = self._versions.get(state.chat_title, 0)
        self._board_seq += 1
        asyncio.create_task(
            self._send_board(
                state.chat_title,
                version,
                self._board_seq,
                allow_finished,
            )
        )

    async def _send_board(
        self,
        chat: str,
        version: int,
        seq: int,
        allow_finished: bool = False,
    ) -> None:
        async with self._board_lock:
            state = self.games.get(chat)
            if state is None:
                return
            if state.phase == PHASE_FINISHED and not allow_finished:
                return
            cached = self._image_cache.get(chat)
            if cached is not None and cached[0] == version:
                image = cached[1]
            else:
                snapshot = GameState.from_dict(state.to_dict())
                try:
                    image = await asyncio.to_thread(
                        render.render_board_png, snapshot, self.config.board_font
                    )
                except Exception as exc:
                    self.logger.warning("生成棋盘图失败：%s", exc)
                    return
                self._image_cache[chat] = (version, image)
            latest = self.games.get(chat)
            if latest is not state:
                return
            if state.phase == PHASE_FINISHED and not allow_finished:
                return
            if not self._can_send(chat):
                return
            try:
                await self.client.send(
                    render.board_caption(state),
                    request_id=f"board-{seq}",
                    image=image,
                    image_name="monopoly_board.png",
                )
            except Exception:
                self.logger.exception("发送棋盘图失败")

    def _can_send(self, chat: str) -> bool:
        client = self.client
        if client is None or not getattr(client, "connected", False):
            return False
        context = getattr(client, "context", None)
        if context is None or not context.chat_title:
            return False
        return context.chat_title == chat

    # ---------------------------------------------------------------- 辅助

    def _resolve_chat(self) -> str:
        context = getattr(self.client, "context", None) if self.client else None
        if context is not None and context.chat_title:
            return context.chat_title
        active = [
            title
            for title, state in self.games.items()
            if state.phase in (PHASE_LOBBY, PHASE_PLAYING)
        ]
        if len(active) == 1:
            return active[0]
        return ""

    def _other_active(self, chat: str) -> Optional[tuple[str, GameState]]:
        for title, state in self.games.items():
            if title == chat:
                continue
            if state.phase in (PHASE_LOBBY, PHASE_PLAYING):
                return title, state
        return None

    def _reward_if_needed(self, state: GameState) -> None:
        """对局结束后给赢家与未破产玩家发放金币/魅力，幂等键按对局固定。"""
        if state.phase != PHASE_FINISHED or not state.winner:
            return
        if not self.config.reward_enabled:
            return
        if not state.created_at:
            self.logger.warning("对局缺少 created_at，跳过奖励：%s",
                                state.chat_title)
            return
        key = f"monopoly:{state.chat_title}:{state.created_at}"
        if key in self._rewarded:
            return
        self._rewarded.add(key)

        config = self.config
        if not (config.winner_coins or config.winner_charm
                or config.participant_coins or config.participant_charm):
            return
        if not config.database_url:
            self.logger.warning("未配置 database_url，跳过奖励：%s",
                                state.chat_title)
            return

        chat_title = state.chat_title
        winner = state.winner
        players = [p.name for p in state.active_players()]
        if winner not in players:
            players.append(winner)

        def worker():
            client = DatabaseClient(config.database_url, config.database_token,
                                    config.reward_timeout_seconds)
            for name in players:
                is_winner = name == winner
                coins = config.winner_coins if is_winner else config.participant_coins
                charm = config.winner_charm if is_winner else config.participant_charm
                if not coins and not charm:
                    continue
                suffix = "win" if is_winner else "play"
                try:
                    client.rewards(
                        chat_title, name, "monopoly",
                        f"{key}:{suffix}:{name}",
                        coins=coins, charm=charm,
                    )
                except RewardError as exc:
                    self.logger.warning("奖励发放失败 %s/%s：%s",
                                        chat_title, name, exc)

        threading.Thread(target=worker, daemon=True,
                         name="monopoly-rewards").start()

    def _save(self, state: GameState) -> None:
        state.updated_at = datetime.now().astimezone().isoformat(timespec="seconds")
        self._versions[state.chat_title] = self._versions.get(state.chat_title, 0) + 1
        self.store.save(self.games)

    def _has_loop(self) -> bool:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return False
        return True

    def _spawn(self, coro) -> None:
        if not self._has_loop():
            coro.close()
            return
        asyncio.create_task(coro)


def _chunks(text: str, limit: int = COMMAND_TEXT_LIMIT) -> list[str]:
    if not text:
        return []
    chunks: list[str] = []
    buffer = ""
    for line in text.splitlines():
        while len(line) > limit:
            if buffer:
                chunks.append(buffer)
                buffer = ""
            chunks.append(line[:limit])
            line = line[limit:]
        candidate = line if not buffer else buffer + "\n" + line
        if len(candidate) > limit:
            chunks.append(buffer)
            buffer = line
        else:
            buffer = candidate
    if buffer:
        chunks.append(buffer)
    return chunks


def _request_id(prefix: str) -> str:
    return f"{prefix}-{int(datetime.now().timestamp() * 1000)}"
