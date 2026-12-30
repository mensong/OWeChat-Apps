"""运行时段总开关：时段判定、指令拦截、例外指令与配置校验。"""
from datetime import datetime, timedelta, timezone

import pytest

from game.config import Config, ConfigError
from game.util import in_time_window

TZ = timezone(timedelta(hours=8))
CLOSED_HINT = "当前时间段微信群互动游戏暂时关闭\n请在 08:00~23:00 再开心玩耍。"


def _at(env, hour, minute=0):
    env.clock.t = env.clock.t.replace(hour=hour, minute=minute,
                                      second=0, microsecond=0)


def _now(hour, minute=0):
    return datetime(2026, 12, 2, hour, minute, tzinfo=TZ)


def test_window_boundaries():
    assert not in_time_window(_now(7, 59), "08:00", "23:00")
    assert in_time_window(_now(8, 0), "08:00", "23:00")
    assert in_time_window(_now(22, 59), "08:00", "23:00")
    assert not in_time_window(_now(23, 0), "08:00", "23:00")


def test_window_cross_midnight():
    assert not in_time_window(_now(19, 59), "20:00", "02:00")
    assert in_time_window(_now(20, 0), "20:00", "02:00")
    assert in_time_window(_now(23, 30), "20:00", "02:00")
    assert in_time_window(_now(1, 59), "20:00", "02:00")
    assert not in_time_window(_now(2, 0), "20:00", "02:00")
    assert not in_time_window(_now(12, 0), "20:00", "02:00")


def test_window_equal_means_all_day():
    assert in_time_window(_now(3), "10:00", "10:00")
    assert in_time_window(_now(3), "00:00", "24:00")


def test_closed_command_gets_hint_without_effect(env_factory):
    env = env_factory(service_window_start="08:00", service_window_end="23:00")
    _at(env, 3)
    assert env.send("张三", "签到") == CLOSED_HINT
    player = env.store.get_player(env.group, "张三")
    assert player.last_signin_date is None
    assert player.coins == 200


def test_open_window_runs_command(env_factory):
    env = env_factory(service_window_start="08:00", service_window_end="23:00")
    _at(env, 8)
    assert "签到成功" in env.send("张三", "签到")


def test_closed_hint_cooldown_per_user(env_factory):
    env = env_factory(service_window_start="08:00", service_window_end="23:00")
    _at(env, 3)
    assert env.send("张三", "签到") == CLOSED_HINT
    count = len(env.sender.sent)
    env.send("张三", "打工")
    assert len(env.sender.sent) == count
    assert env.send("李四", "打工") == CLOSED_HINT


def test_exempt_command_runs_when_closed(env_factory):
    env = env_factory(service_window_start="08:00", service_window_end="23:00",
                      service_window_exempt_commands=["抢红包"])
    _at(env, 3)
    assert env.send("张三", "抢红包") == "现在还没有红包，等机器人发吧。"


def test_exempt_alias_runs_when_closed(env_factory):
    env = env_factory(service_window_start="08:00", service_window_end="23:00",
                      service_window_exempt_commands=["签到"],
                      command_aliases={"签到": ["打卡"]})
    _at(env, 3)
    assert "签到成功" in env.send("张三", "打卡")


def test_auto_reply_replaced_when_closed(env_factory):
    env = env_factory(
        service_window_start="08:00", service_window_end="23:00",
        auto_replies=[{"name": "问候", "pattern": "^你好$",
                       "replies": ["你好呀"], "cooldown_seconds": 0}])
    _at(env, 3)
    assert env.send("张三", "你好") == CLOSED_HINT


def test_usage_hint_replaced_when_closed(env_factory):
    env = env_factory(service_window_start="08:00", service_window_end="23:00")
    _at(env, 3)
    assert env.send("张三", "转账") == CLOSED_HINT


def test_hot_reload_window(env_factory):
    env = env_factory(service_window_start="08:00", service_window_end="23:00")
    _at(env, 3)
    assert env.send("张三", "签到") == CLOSED_HINT
    data = env.cfg.as_dict()
    data.update(service_window_start="00:00", service_window_end="24:00")
    env.engine.apply_config(Config(data))
    assert "签到成功" in env.send("张三", "签到", advance=61)


@pytest.mark.parametrize("key,value", [
    ("service_window_start", "8:00"),
    ("service_window_start", "24:00"),
    ("service_window_end", "00:00"),
    ("service_window_end", "24:30"),
    ("service_window_exempt_commands", "抢红包"),
    ("service_closed_cooldown_seconds", -1),
])
def test_invalid_window_config_rejected(cfg, key, value):
    data = cfg.as_dict()
    data[key] = value
    with pytest.raises(ConfigError):
        Config(data)


def test_valid_window_config(cfg):
    data = cfg.as_dict()
    data.update(service_window_start="20:00", service_window_end="02:00",
                service_window_exempt_commands=["抢红包"],
                service_closed_cooldown_seconds=0)
    Config(data)
