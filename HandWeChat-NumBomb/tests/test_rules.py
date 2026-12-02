# -*- coding: utf-8 -*-
"""hello.rules 规则构造测试：默认规则推导、config 覆盖、正则命中边界。"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest

from helpers import make_config
from numbomb.app import default_rules, resolve_rules
from numbomb.config import GameConfig


def _regexes(config: GameConfig) -> list:
    return [item["regex"] for item in default_rules(config)]


def _matches(rules: list, text: str) -> bool:
    return any(re.search(item["regex"], text) for item in rules)


def test_default_rules_cover_all_commands():
    regexes = _regexes(make_config())
    # 6 条精确指令 + 报数前缀 + 纯整数 = 8 条
    assert len(regexes) == 8
    for cmd in (
        "启动数字炸弹", "结束数字炸弹", "报名", "取消报名", "开始", "帮助",
    ):
        assert rf"^{cmd}$" in regexes
    assert r"^报数\s*\d+$" in regexes
    assert r"^\d+$" in regexes


def test_default_rules_without_baosu_prefix():
    rules = default_rules(make_config(allow_baosu_prefix=False))
    assert len(rules) == 7
    assert not any("报数" in item["regex"] for item in rules)


def test_default_rules_match_engine_inputs():
    rules = default_rules(make_config())
    assert _matches(rules, "启动数字炸弹")
    assert _matches(rules, "结束数字炸弹")
    assert _matches(rules, "报名")
    assert _matches(rules, "取消报名")
    assert _matches(rules, "开始")
    assert _matches(rules, "帮助")
    assert _matches(rules, "42")
    assert _matches(rules, "报数 50")
    assert _matches(rules, "报数50")


def test_default_rules_reject_unrelated_texts():
    rules = default_rules(make_config())
    # 非锚定会让 "报名" 误命中 "报名了吗"，精确锚定必须挡住这些
    for text in ("报名了吗", "开始了吗", "启动数字炸弹1", "帮助我", "报数 abc",
                 "42.5", "-7", "签到"):
        assert not _matches(rules, text), text


def test_resolve_rules_config_overrides_default():
    override = [{"keywords": ["自定义"]}]
    config = make_config(rules=override)
    assert resolve_rules(config) is override
    # None（缺省）回落到内置默认
    assert resolve_rules(make_config()) == default_rules(make_config())


def test_load_rules_from_config_file(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps({"rules": [{"regex": "^签到$"}]}, ensure_ascii=False),
        encoding="utf-8",
    )
    config = GameConfig.load(str(path))
    assert config.rules == [{"regex": "^签到$"}]


def test_load_rules_null_means_default(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"rules": None}), encoding="utf-8")
    config = GameConfig.load(str(path))
    assert config.rules is None
    assert resolve_rules(config) == default_rules(config)


def test_load_rejects_empty_rules(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"rules": []}), encoding="utf-8")
    with pytest.raises(ValueError):
        GameConfig.load(str(path))


def test_load_rejects_empty_rule_item(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"rules": [{}]}), encoding="utf-8")
    with pytest.raises(ValueError):
        GameConfig.load(str(path))
