# -*- coding: utf-8 -*-
import json

import pytest

from handwechat_llm.config import Persona
from handwechat_llm.persona import (
    PersonaCommand,
    PersonaManager,
    parse_command,
)


def _personas():
    return (
        Persona("微信群AI助手", "通用助手", "提示-助手"),
        Persona("可爱软妹子", "软萌妹妹", "提示-软妹"),
        Persona("黑丝御姐", "成熟御姐", "提示-御姐"),
    )


@pytest.mark.parametrize(
    "text, expected",
    [
        ("机器人列表", PersonaCommand("list")),
        ("机器人 列表", PersonaCommand("list")),
        ("  机器人列表 ", PersonaCommand("list")),
        ("切换机器人-可爱软妹子", PersonaCommand("switch", "可爱软妹子")),
        ("切换机器人－可爱软妹子", PersonaCommand("switch", "可爱软妹子")),
        ("切换机器人：可爱软妹子", PersonaCommand("switch", "可爱软妹子")),
        ("切换机器人 可爱软妹子", PersonaCommand("switch", "可爱软妹子")),
        ("切换机器人可爱软妹子", PersonaCommand("switch", "可爱软妹子")),
        ("切换机器人-「可爱软妹子」", PersonaCommand("switch", "可爱软妹子")),
        ("切换机器人", PersonaCommand("switch", "")),
    ],
)
def test_parse_command(text, expected):
    assert parse_command(text) == expected


@pytest.mark.parametrize(
    "text", ["你好", "机器人列表是什么", "列表机器人", "", "   "]
)
def test_parse_command_not_matched(text):
    assert parse_command(text) is None


def test_manager_defaults_and_list(tmp_path):
    manager = PersonaManager(
        _personas(), "微信群AI助手", tmp_path / "state.json"
    )
    assert manager.current.name == "微信群AI助手"
    text = manager.render_list()
    assert "当前人格：微信群AI助手" in text
    assert "1. 微信群AI助手（当前）：通用助手" in text
    assert "2. 可爱软妹子：软萌妹妹" in text
    assert "切换机器人-人格名" in text


def test_switch_persists_and_reloads(tmp_path):
    state = tmp_path / "data" / "persona_state.json"
    manager = PersonaManager(_personas(), "微信群AI助手", state)
    persona = manager.switch("可爱软妹子")
    assert persona.name == "可爱软妹子"
    assert manager.current.name == "可爱软妹子"
    assert json.loads(state.read_text(encoding="utf-8")) == {
        "persona": "可爱软妹子"
    }
    reloaded = PersonaManager(_personas(), "微信群AI助手", state)
    assert reloaded.current.name == "可爱软妹子"


def test_switch_unknown_keeps_current(tmp_path):
    state = tmp_path / "state.json"
    manager = PersonaManager(_personas(), "微信群AI助手", state)
    assert manager.switch("不存在") is None
    assert manager.current.name == "微信群AI助手"
    assert not state.exists()


def test_switch_tolerates_quotes(tmp_path):
    manager = PersonaManager(
        _personas(), "微信群AI助手", tmp_path / "state.json"
    )
    assert manager.switch("「黑丝御姐」").name == "黑丝御姐"


def test_invalid_state_falls_back_to_default(tmp_path):
    state = tmp_path / "state.json"
    state.write_text("not json", encoding="utf-8")
    manager = PersonaManager(_personas(), "微信群AI助手", state)
    assert manager.current.name == "微信群AI助手"


def test_unknown_state_persona_falls_back_to_default(tmp_path):
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"persona": "已删除"}), encoding="utf-8")
    manager = PersonaManager(_personas(), "微信群AI助手", state)
    assert manager.current.name == "微信群AI助手"
