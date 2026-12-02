# -*- coding: utf-8 -*-
"""会话层测试：指令路由、置顶与回复。"""

from __future__ import annotations

from pathlib import Path

from handwechat_gateway_sdk import GatewayContext, Offer, PinInfo, ResponseItem

from monopoly.config import AppConfig
from monopoly.session import MonopolySession, parse_command
from monopoly.store import StateStore


class FixedRng:
    def randint(self, low: int, high: int) -> int:
        return 2

    def shuffle(self, items) -> None:
        return None


class SeqRng(FixedRng):
    def __init__(self, values: list[int]) -> None:
        self.values = list(values)

    def randint(self, low: int, high: int) -> int:
        value = self.values.pop(0)
        return max(low, min(value, high))


class FakeClient:
    def __init__(self, chat: str = "测试群") -> None:
        self.context = GatewayContext(
            online=True,
            listener_running=True,
            attached=True,
            chat_title=chat,
            chat_type="group",
            health_ok=True,
            upstream_connected=True,
        )
        self.connected = True
        self.sent: list[str] = []

    async def send(self, text, request_id="", dispatch_id="", image=None,
                   image_name="image") -> None:
        self.sent.append(text)


def make_session(tmp_path: Path, chat: str = "测试群", rng=None):
    config = AppConfig(
        board_image=False,
        turn_timeout_seconds=0,
        mention_players=False,
    )
    store = StateStore(tmp_path / "games.json")
    session = MonopolySession(config, store, rng=rng or FixedRng())
    client = FakeClient(chat)
    session.attach(client)
    return session, client


_counter = 0


def make_offer(
    content: str,
    sender: str,
    *,
    response: tuple[ResponseItem, ...] = (),
    dispatch: str = "",
) -> Offer:
    global _counter
    _counter += 1
    return Offer(
        offer_id=f"o-{_counter}",
        dispatch_id=dispatch or f"d-{_counter}",
        pinned=True,
        deadline_ms=800,
        pin=None,
        content=content,
        sender=sender,
        message={"id": str(_counter), "sender": sender, "content": content},
        response=response,
    )


def texts(decision) -> str:
    return "\n".join(item.text or "" for item in decision.response or ())


def test_parse_command() -> None:
    assert parse_command("摇")[0] == "roll"
    assert parse_command("开")[0] == ""
    assert parse_command("加")[0] == "join"
    assert parse_command("终")[0] == ""
    assert parse_command("买")[0] == "buy"
    assert parse_command("过")[0] == "decline"
    assert parse_command("完")[0] == "end_turn"
    assert parse_command("保")[0] == "bail"
    assert parse_command("卡")[0] == "card"
    assert parse_command("看")[0] == "view"
    assert parse_command("产")[0] == "assets"
    assert parse_command("帮")[0] == "help"
    assert parse_command("建") == ("build", "")
    assert parse_command("建 地中海大道") == ("build", "地中海大道")
    assert parse_command("押 地中海大道") == ("mortgage", "地中海大道")
    assert parse_command("赎 地中海大道") == ("unmortgage", "地中海大道")
    assert parse_command("契 地中海大道") == ("deed", "地中海大道")
    assert parse_command("建议")[0] == ""
    assert parse_command("掷 骰 子")[0] == "roll"
    assert parse_command("骰子")[0] == "roll"
    assert parse_command("般子")[0] == "roll"
    assert parse_command("建房 地中海大道") == ("build", "地中海大道")
    assert parse_command("抵押地中海大道") == ("mortgage", "地中海大道")
    assert parse_command("赎回地中海大道") == ("unmortgage", "地中海大道")
    assert parse_command("地契地中海大道") == ("deed", "地中海大道")
    assert parse_command("开始大富翁")[0] == "start"
    assert parse_command("开始游戏")[0] == "start_game"
    assert parse_command("结束回合")[0] == "end_turn"
    assert parse_command("结束大富翁")[0] == "end_game"
    assert parse_command("随便聊聊")[0] == ""


def test_one_char_flow(tmp_path: Path) -> None:
    session, _ = make_session(tmp_path, rng=SeqRng([1, 2]))
    decision = session.on_offer(make_offer("开始大富翁", "张三"))
    assert decision.state == "lobby"
    decision = session.on_offer(make_offer("加", "李四"))
    assert "李四" in texts(decision)
    decision = session.on_offer(make_offer("开始大富翁", "李四"))
    assert "只有房主" in texts(decision)
    decision = session.on_offer(make_offer("开始大富翁", "张三"))
    assert decision.state == "playing"

    session.on_offer(make_offer("摇", "张三"))
    decision = session.on_offer(make_offer("买", "张三"))
    assert "买下" in texts(decision)
    decision = session.on_offer(make_offer("押 波罗的海大道", "张三"))
    assert "抵押" in texts(decision)
    decision = session.on_offer(make_offer("赎 波罗的海大道", "张三"))
    assert "赎回" in texts(decision)
    session.on_offer(make_offer("完", "张三"))

    decision = session.on_offer(make_offer("看", "李四"))
    assert "第 1 回合" in texts(decision)
    decision = session.on_offer(make_offer("产", "李四"))
    assert "资产" in texts(decision)
    decision = session.on_offer(make_offer("契 地中海大道", "李四"))
    assert "地中海大道" in texts(decision)
    decision = session.on_offer(make_offer("帮", "张三"))
    assert "指令" in texts(decision)

    decision = session.on_offer(make_offer("结束大富翁", "李四"))
    assert "只有房主" in texts(decision)
    decision = session.on_offer(make_offer("结束大富翁", "张三"))
    assert decision.pin is False


def test_lobby_and_play_flow(tmp_path: Path) -> None:
    session, _ = make_session(tmp_path)
    decision = session.on_offer(make_offer("开始大富翁", "张三"))
    assert decision.action == "consume"
    assert decision.pin is True
    assert decision.state == "lobby"
    assert "房间已创建" in texts(decision)

    decision = session.on_offer(make_offer("加入", "李四"))
    assert "李四" in texts(decision)

    decision = session.on_offer(make_offer("开始游戏", "张三"))
    assert decision.state == "playing"
    assert "游戏开始" in texts(decision)

    decision = session.on_offer(make_offer("摇", "李四"))
    assert "还没轮到你" in texts(decision)

    decision = session.on_offer(make_offer("摇", "张三"))
    assert "骰子" in texts(decision)
    assert decision.pin is True

    decision = session.on_offer(make_offer("帮助", "李四"))
    assert "指令" in texts(decision)

    decision = session.on_offer(make_offer("结束大富翁", "李四"))
    assert "只有房主" in texts(decision)

    decision = session.on_offer(make_offer("结束大富翁", "张三"))
    assert decision.pin is False
    assert decision.state is None
    assert "总资产" in texts(decision)


def test_unknown_message_is_rewritten(tmp_path: Path) -> None:
    session, _ = make_session(tmp_path)
    session.on_offer(make_offer("开始大富翁", "张三"))
    decision = session.on_offer(make_offer("今天天气不错", "张三"))
    assert decision.action == "rewrite"


def test_non_player_command_rejected(tmp_path: Path) -> None:
    session, _ = make_session(tmp_path)
    session.on_offer(make_offer("开始大富翁", "张三"))
    session.on_offer(make_offer("加入", "李四"))
    session.on_offer(make_offer("开始游戏", "张三"))
    decision = session.on_offer(make_offer("摇", "王五"))
    assert "不在本局" in texts(decision)


def test_game_in_other_chat_rejected(tmp_path: Path) -> None:
    session, client = make_session(tmp_path)
    session.on_offer(make_offer("开始大富翁", "张三"))
    client.context = GatewayContext(chat_title="另一个群", chat_type="group")
    decision = session.on_offer(make_offer("开始大富翁", "王五"))
    assert decision.pin is False
    assert "另一局" in texts(decision)


def test_duplicate_dispatch_ignored(tmp_path: Path) -> None:
    session, _ = make_session(tmp_path)
    offer = make_offer("开始大富翁", "张三", dispatch="dup-1")
    first = session.on_offer(offer)
    assert first.action == "consume"
    second = session.on_offer(offer)
    assert second.action == "rewrite"


def test_existing_response_items_kept(tmp_path: Path) -> None:
    session, _ = make_session(tmp_path)
    existing = ResponseItem(id="r-1", app="fixer", text="已有回复")
    decision = session.on_offer(
        make_offer("开始大富翁", "张三", response=(existing,))
    )
    assert decision.response[0].id == "r-1"
    assert decision.response[0].text is None


def test_pin_expiry_pauses_game(tmp_path: Path) -> None:
    session, _ = make_session(tmp_path)
    session.on_offer(make_offer("开始大富翁", "张三"))
    session.on_offer(make_offer("加入", "李四"))
    session.on_offer(make_offer("开始游戏", "张三"))
    session.on_pin_expired(PinInfo(app_id="monopoly", state="playing"))
    state = session.games["测试群"]
    assert state.paused is True


def test_resume_with_keyword(tmp_path: Path) -> None:
    session, _ = make_session(tmp_path)
    session.on_offer(make_offer("开始大富翁", "张三"))
    session.on_offer(make_offer("加入", "李四"))
    session.on_offer(make_offer("开始游戏", "张三"))
    session.on_pin_expired(PinInfo(app_id="monopoly", state="playing"))
    decision = session.on_offer(make_offer("继续大富翁", "张三"))
    assert "已恢复" in texts(decision)
    assert session.games["测试群"].paused is False


def test_buy_and_pay_rent(tmp_path: Path) -> None:
    session, _ = make_session(tmp_path, rng=SeqRng([1, 2, 1, 2]))
    session.on_offer(make_offer("开始大富翁", "张三"))
    session.on_offer(make_offer("加入", "李四"))
    session.on_offer(make_offer("开始游戏", "张三"))

    decision = session.on_offer(make_offer("摇", "张三"))
    assert "波罗的海大道" in texts(decision)
    decision = session.on_offer(make_offer("买地", "张三"))
    assert "买下 波罗的海大道" in texts(decision)

    decision = session.on_offer(make_offer("地契 波罗的海大道", "李四"))
    assert "当前拥有者：张三" in texts(decision)

    session.on_offer(make_offer("结束回合", "张三"))
    decision = session.on_offer(make_offer("摇", "李四"))
    assert "租金 4" in texts(decision)
    state = session.games["测试群"]
    assert state.player("张三").cash == 1444
    assert state.player("李四").cash == 1496


def test_turn_timeout_skips_player(tmp_path: Path) -> None:
    import asyncio

    config = AppConfig(
        board_image=False,
        turn_timeout_seconds=0.2,
        remind_seconds=0,
        mention_players=False,
    )
    store = StateStore(tmp_path / "games.json")
    session = MonopolySession(config, store, rng=FixedRng())
    client = FakeClient("测试群")
    session.attach(client)

    async def scenario() -> None:
        session.on_offer(make_offer("开始大富翁", "张三"))
        session.on_offer(make_offer("加入", "李四"))
        session.on_offer(make_offer("开始游戏", "张三"))
        await asyncio.sleep(0.35)
        state = session.games["测试群"]
        assert state.current_player.name == "李四"
        assert any("你可以" in text for text in client.sent)
        session.close()

    asyncio.run(scenario())


def test_roll_into_pending_buy_sends_board(tmp_path: Path, monkeypatch) -> None:
    import asyncio

    monkeypatch.setattr(
        "monopoly.session.render.render_board_png",
        lambda state, font="": b"png",
    )
    config = AppConfig(
        board_image=True,
        turn_timeout_seconds=0,
        mention_players=False,
    )
    session = MonopolySession(
        config,
        StateStore(tmp_path / "games.json"),
        rng=SeqRng([1, 2]),
    )
    client = FakeClient("测试群")
    session.attach(client)

    async def scenario() -> None:
        session.on_offer(make_offer("开始大富翁", "张三"))
        session.on_offer(make_offer("加入", "李四"))
        session.on_offer(make_offer("开始游戏", "张三"))
        await asyncio.sleep(0.2)
        client.sent.clear()
        decision = session.on_offer(make_offer("摇", "张三"))
        assert "波罗的海大道" in texts(decision)
        await asyncio.sleep(0.2)
        assert any("大富翁棋盘" in text for text in client.sent)
        session.close()

    asyncio.run(scenario())


def test_action_without_game_hints_open(tmp_path: Path) -> None:
    session, _ = make_session(tmp_path)
    decision = session.on_offer(make_offer("摇", "张三"))
    assert "先发「开始大富翁」" in texts(decision)
    assert decision.pin is False


def test_prompt_mentions_current_player(tmp_path: Path) -> None:
    session, _ = make_session(tmp_path, rng=SeqRng([1, 2]))
    session.config.mention_players = True
    session.on_offer(make_offer("开始大富翁", "张三"))
    session.on_offer(make_offer("加", "李四"))
    session.on_offer(make_offer("开始大富翁", "张三"))
    decision = session.on_offer(make_offer("摇", "张三"))
    assert "[@张三] 你可以：" in texts(decision)


def test_one_char_cancel_lobby(tmp_path: Path) -> None:
    session, _ = make_session(tmp_path)
    session.on_offer(make_offer("开始大富翁", "张三"))
    decision = session.on_offer(make_offer("结束大富翁", "张三"))
    assert decision.pin is False
    assert "取消" in texts(decision)


def test_one_char_resumes_paused_game(tmp_path: Path) -> None:
    session, _ = make_session(tmp_path, rng=SeqRng([1, 2]))
    session.on_offer(make_offer("开始大富翁", "张三"))
    session.on_offer(make_offer("加", "李四"))
    session.on_offer(make_offer("开始大富翁", "张三"))
    session.on_pin_expired(PinInfo(app_id="monopoly", state="playing"))
    decision = session.on_offer(make_offer("摇", "张三"))
    assert "对局已恢复" in texts(decision)
    assert "骰子" in texts(decision)
    assert session.games["测试群"].paused is False


def test_state_restored_and_resumed(tmp_path: Path) -> None:
    session, _ = make_session(tmp_path)
    session.on_offer(make_offer("开始大富翁", "张三"))
    session.on_offer(make_offer("加入", "李四"))
    session.on_offer(make_offer("开始游戏", "张三"))
    session.close()

    config = AppConfig(
        board_image=False,
        turn_timeout_seconds=0,
        mention_players=False,
    )
    restored = MonopolySession(config, StateStore(tmp_path / "games.json"))
    assert restored.games["测试群"].paused is True

    client = FakeClient("测试群")
    restored.attach(client)
    restored.on_connected(PinInfo(app_id="monopoly", state="playing"))
    assert restored.games["测试群"].paused is False

    decision = restored.on_offer(make_offer("查看", "张三"))
    assert "第 1 回合" in texts(decision)
    restored.close()


def test_end_game_sends_final_board(tmp_path: Path, monkeypatch) -> None:
    import asyncio

    monkeypatch.setattr(
        "monopoly.session.render.render_board_png",
        lambda state, font="": b"png",
    )
    config = AppConfig(
        board_image=True,
        turn_timeout_seconds=0,
        mention_players=False,
    )
    session = MonopolySession(
        config, StateStore(tmp_path / "games.json"), rng=FixedRng()
    )
    client = FakeClient("测试群")
    session.attach(client)

    async def scenario() -> None:
        session.on_offer(make_offer("开始大富翁", "张三"))
        session.on_offer(make_offer("加入", "李四"))
        session.on_offer(make_offer("开始游戏", "张三"))
        await asyncio.sleep(0.2)
        client.sent.clear()
        session.on_offer(make_offer("结束大富翁", "张三"))
        await asyncio.sleep(0.2)
        assert any("大富翁棋盘（对局结束" in text for text in client.sent)
        session.close()

    asyncio.run(scenario())
