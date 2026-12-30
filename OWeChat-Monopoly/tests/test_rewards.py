# -*- coding: utf-8 -*-
"""对局结束奖励发放测试。"""

from __future__ import annotations

import threading

from monopoly import session as session_module
from monopoly.config import AppConfig
from monopoly.models import PHASE_FINISHED, GameState, Player
from monopoly.session import MonopolySession
from monopoly.store import StateStore


class FakeClient:
    def __init__(self, calls: list, expected: int, done: threading.Event):
        self.calls = calls
        self.expected = expected
        self.done = done

    def rewards(self, group, name, reason, idempotency_key,
                coins=0, charm=0.0):
        self.calls.append({
            "group": group, "name": name, "reason": reason,
            "key": idempotency_key, "coins": coins, "charm": charm,
        })
        if len(self.calls) >= self.expected:
            self.done.set()
        return {"coins": 0, "charm": 0}


def make_session(tmp_path, **overrides):
    config = AppConfig()
    for key, value in overrides.items():
        setattr(config, key, value)
    return MonopolySession(config, StateStore(tmp_path / "games.json"))


def finished_state() -> GameState:
    state = GameState(
        chat_title="888 种田大队(32)",
        host="张三",
        phase=PHASE_FINISHED,
        winner="张三",
        created_at="2026-11-30T12:00:00+08:00",
    )
    state.players = [Player("张三"), Player("李四"), Player("王五", bankrupt=True)]
    return state


def test_reward_winner_and_participants(tmp_path, monkeypatch):
    calls = []
    done = threading.Event()
    fake = FakeClient(calls, expected=2, done=done)

    def factory(*args, **kwargs):
        return fake

    monkeypatch.setattr(session_module, "DatabaseClient", factory)
    sim = make_session(
        tmp_path, reward_enabled=True, database_url="http://127.0.0.1:8101",
        winner_coins=1000, winner_charm=5.0,
        participant_coins=200, participant_charm=0.0,
    )
    state = finished_state()
    sim._reward_if_needed(state)
    assert done.wait(2.0), "奖励线程未完成"

    assert [(c["name"], c["coins"], c["charm"]) for c in calls] == [
        ("张三", 1000, 5.0),
        ("李四", 200, 0.0),
    ]
    assert all(c["group"] == "888 种田大队(32)" for c in calls)
    assert calls[0]["key"].endswith(":win:张三")
    assert calls[1]["key"].endswith(":play:李四")

    # 同一局重复调用不会重复发放
    sim._reward_if_needed(state)
    assert len(calls) == 2


def test_reward_disabled(tmp_path, monkeypatch):
    calls = []
    done = threading.Event()
    fake = FakeClient(calls, expected=1, done=done)

    monkeypatch.setattr(session_module, "DatabaseClient", lambda *a, **k: fake)
    sim = make_session(tmp_path, reward_enabled=False)
    sim._reward_if_needed(finished_state())
    assert not done.wait(0.2)
    assert calls == []


def test_reward_skips_without_created_at(tmp_path, monkeypatch):
    calls = []
    done = threading.Event()
    fake = FakeClient(calls, expected=1, done=done)

    monkeypatch.setattr(session_module, "DatabaseClient", lambda *a, **k: fake)
    sim = make_session(tmp_path, reward_enabled=True)
    state = finished_state()
    state.created_at = ""
    sim._reward_if_needed(state)
    assert not done.wait(0.2)
    assert calls == []
