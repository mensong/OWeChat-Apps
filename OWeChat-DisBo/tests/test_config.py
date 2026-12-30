# -*- coding: utf-8 -*-
"""配置加载与校验测试。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from disbo.config import GameConfig


def _write(tmp_path, data):
    path = tmp_path / "config.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return str(path)


def test_defaults_are_valid():
    config = GameConfig()
    assert config.app_id == "dice-game"
    assert config.pin_hold_seconds > config.bet_window_seconds


def test_load_overrides(tmp_path):
    path = _write(tmp_path, {
        "bet_window_seconds": 10,
        "pin_hold_seconds": 30,
        "min_bet": 5,
    })
    config = GameConfig.load(path)
    assert config.bet_window_seconds == 10.0
    assert config.pin_hold_seconds == 30.0
    assert config.min_bet == 5


def test_pin_hold_must_exceed_window(tmp_path):
    path = _write(tmp_path, {
        "bet_window_seconds": 30,
        "pin_hold_seconds": 30,
    })
    with pytest.raises(ValueError):
        GameConfig.load(path)


def test_late_bet_grace_validation(tmp_path):
    path = _write(tmp_path, {"late_bet_grace_seconds": 40})
    with pytest.raises(ValueError):
        GameConfig.load(path)
    path = _write(tmp_path, {"late_bet_grace_seconds": -1})
    with pytest.raises(ValueError):
        GameConfig.load(path)
    path = _write(tmp_path, {"late_bet_grace_seconds": 0})
    assert GameConfig.load(path).late_bet_grace_seconds == 0.0


def test_unknown_key_rejected(tmp_path):
    path = _write(tmp_path, {"unknown_key": 1})
    with pytest.raises(ValueError):
        GameConfig.load(path)


def test_invalid_types_rejected(tmp_path):
    path = _write(tmp_path, {"min_bet": "10"})
    with pytest.raises(ValueError):
        GameConfig.load(path)
    path = _write(tmp_path, {"bet_window_seconds": "30s"})
    with pytest.raises(ValueError):
        GameConfig.load(path)


def test_rules_null_allowed_and_empty_rejected(tmp_path):
    path = _write(tmp_path, {"rules": None})
    assert GameConfig.load(path).rules is None
    path = _write(tmp_path, {"rules": []})
    with pytest.raises(ValueError):
        GameConfig.load(path)
