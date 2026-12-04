"""金币新增来源：打工、每日任务、打劫、红包、连签宝箱。"""
from datetime import timedelta

import pytest

from game.redpacket import RedPacketScheduler
from game.rng import Rng


def coins(env, name):
    return env.store.get_player(env.group, name).coins


def build_env(env_factory, **overrides):
    return env_factory(**overrides)


FIXED_EVENTS = [{"text": "搬砖", "coins_min": 40, "coins_max": 40, "weight": 1}]


# ---------- 打卡：打零工 ----------

def test_odd_job_scales_event_reward(env_factory):
    e = build_env(env_factory, work_events=FIXED_EVENTS, odd_job_reward_coeff=0.5)
    e.send("张三", "你好")
    before = coins(e, "张三")
    reply = e.send("张三", "打工")
    assert "搬砖" in reply
    assert coins(e, "张三") == before + 20
    assert e.store.get_daily(e.group, e.clock.t.date().isoformat(), "张三", "job")[0] == 1


def test_odd_job_reward_cap(env_factory):
    e = build_env(env_factory, work_events=FIXED_EVENTS,
                  odd_job_reward_coeff=100, odd_job_reward_cap=888)
    e.send("张三", "你好")
    reply = e.send("张三", "打工")
    assert "赚到 888 金币" in reply
    assert coins(e, "张三") == 200 + 888


def test_odd_job_loss_cap(env_factory):
    e = build_env(env_factory, work_events=[
        {"text": "被罚", "coins_min": -50, "coins_max": -50, "weight": 1}],
        odd_job_reward_coeff=100, odd_job_reward_cap=888, initial_coins=5000)
    e.send("张三", "你好")
    reply = e.send("张三", "打工")
    assert "倒贴 888 金币" in reply
    assert coins(e, "张三") == 5000 - 888


def test_slave_work_not_affected_by_odd_job_cap(env_factory):
    e = build_env(env_factory, work_events=FIXED_EVENTS,
                  slave_work_reward_coeff=100, odd_job_reward_cap=10,
                  slave_work_cooldown_minutes=0, initial_coins=10000)
    e.send("张三", "你好")
    e.send("张三", "购买奴隶@李四")
    before = coins(e, "张三")
    reply = e.send("张三", "奴隶打工")
    assert "为主人赚得 4000 金币" in reply
    assert coins(e, "张三") == before + 4000


def test_odd_job_cooldown_and_daily_limit(env_factory):
    e = build_env(env_factory, work_events=FIXED_EVENTS,
                  odd_job_cooldown_minutes=5, odd_job_max_per_day=1)
    e.send("张三", "你好")
    e.send("张三", "打工")
    reply = e.send("张三", "打工", advance=6)
    assert "分钟后再来" in reply
    e.clock.advance(minutes=6)
    reply = e.send("张三", "打工", advance=6)
    assert "今天的打工次数已用完" in reply


def test_odd_job_negative_event_never_below_zero(env_factory):
    e = build_env(env_factory, work_events=[
        {"text": "被罚", "coins_min": -800, "coins_max": -800, "weight": 1}],
        odd_job_reward_coeff=1.0)
    e.send("张三", "你好")
    reply = e.send("张三", "打工")
    assert coins(e, "张三") == 0
    assert "-" in reply or "倒贴" in reply


def test_slave_work_reward_coeff(env_factory):
    e = build_env(env_factory, work_events=FIXED_EVENTS, slave_work_reward_coeff=2.0,
                  slave_work_cooldown_minutes=0)
    e.send("张三", "你好")
    e.send("张三", "购买奴隶@李四")
    before = coins(e, "张三")
    reply = e.send("张三", "奴隶打工")
    assert "为主人赚得 80 金币" in reply
    assert coins(e, "张三") == before + 80


def test_slave_work_negative_scaled(env_factory):
    e = build_env(env_factory, work_events=[
        {"text": "被罚", "coins_min": -50, "coins_max": -50, "weight": 1}],
        slave_work_reward_coeff=2.0, slave_work_cooldown_minutes=0,
        initial_coins=1000)
    e.send("张三", "你好")
    e.send("张三", "购买奴隶@李四")
    before = coins(e, "张三")
    reply = e.send("张三", "奴隶打工")
    assert "损失 100 金币" in reply
    assert coins(e, "张三") == before - 100


# ---------- 每日任务 ----------

def test_daily_tasks_claim_and_not_repeat(env_factory):
    e = build_env(env_factory, daily_task_chat_count=1,
                  daily_task_reward_chat=200, daily_task_reward_signin=200)
    e.send("张三", "签到")
    before = coins(e, "张三")
    reply = e.send("张三", "今日任务")
    assert "[已领]" in reply
    assert coins(e, "张三") == before + 400
    before = coins(e, "张三")
    e.send("张三", "今日任务", advance=6)
    assert coins(e, "张三") == before


def test_daily_tasks_gift_and_job(env_factory):
    e = build_env(env_factory, work_events=FIXED_EVENTS,
                  daily_task_chat_count=99,
                  daily_task_reward_gift=300, daily_task_reward_job=200)
    e.send("张三", "你好")
    e.send("张三", "送礼@李四玫瑰")
    before = coins(e, "张三")
    e.send("张三", "打工")
    reply = e.send("张三", "今日任务")
    # 送礼 300 + 打工 200；打工本身还有 20 收益已单独计入
    assert coins(e, "张三") == before + 20 + 500
    assert "送出一份礼物" in reply


def test_daily_tasks_all_bonus(env_factory):
    e = build_env(env_factory, work_events=FIXED_EVENTS,
                  daily_task_chat_count=1,
                  daily_task_reward_chat=10, daily_task_reward_signin=10,
                  daily_task_reward_gift=10, daily_task_reward_job=10,
                  daily_task_reward_train=10, daily_task_all_bonus=500)
    e.send("张三", "签到")
    e.send("张三", "你好")
    e.send("张三", "送礼@李四玫瑰")
    e.send("张三", "打工")
    today = e.clock.t.date().isoformat()
    e.store.incr_daily(e.group, today, "张三", "interaction", 1, 0)
    before = coins(e, "张三")
    e.send("张三", "今日任务", advance=6)
    assert coins(e, "张三") == before + 50 + 500


# ---------- 打劫 ----------

def test_rob_success_transfers_coins(env_factory):
    e = build_env(env_factory, rob_chance_equal=1.0,
                  rob_loot_rate_min=0.1, rob_loot_rate_max=0.1,
                  rob_loot_max=2000)
    e.send("张三", "你好")
    e.send("李四", "你好")
    target_before = coins(e, "李四")
    loot = -(-target_before * 10 // 100)  # ceil(10%)
    reply = e.send("张三", "打劫@李四")
    assert "成功" in reply and str(loot) in reply
    assert coins(e, "李四") == target_before - loot
    assert coins(e, "张三") == 200 + loot


def test_rob_failure_pays_penalty(env_factory):
    e = build_env(env_factory, rob_chance_equal=0.0,
                  rob_penalty_rate=0.1, rob_penalty_min=50, rob_penalty_max=500)
    e.send("张三", "你好")
    e.send("李四", "你好")
    reply = e.send("张三", "打劫@李四")
    assert "失败" in reply
    # 200 的 10% = 20，但下限 50
    assert coins(e, "张三") == 150
    assert coins(e, "李四") == 250


def test_rob_rejects_self_and_phantom(env_factory):
    e = build_env(env_factory, rob_chance_equal=1.0)
    e.send("张三", "你好")
    assert "不能打劫自己" in e.send("张三", "打劫@张三")
    e.send("张三", "送礼@鬼魂玫瑰")  # 送礼会给未发言的人建影子玩家
    assert "没钱可抢" in e.send("张三", "打劫@鬼魂", advance=6)
    assert "未找到玩家" in e.send("张三", "打劫@路人甲", advance=6)


def test_rob_robbed_daily_limit(env_factory):
    e = build_env(env_factory, rob_chance_equal=1.0,
                  rob_robbed_max_per_day=1, rob_cooldown_minutes=0)
    e.send("张三", "你好")
    e.send("王五", "你好")
    e.send("李四", "你好")
    e.send("张三", "打劫@李四")
    reply = e.send("王五", "打劫@李四")
    assert "已经被抢够了" in reply


def test_rob_daily_limit(env_factory):
    e = build_env(env_factory, rob_chance_equal=1.0,
                  rob_cooldown_minutes=0, rob_max_per_day=1)
    e.send("张三", "你好")
    e.send("李四", "你好")
    e.send("王五", "你好")
    e.send("张三", "打劫@李四")
    reply = e.send("张三", "打劫@王五")
    assert "打劫次数已用完" in reply


# ---------- 每日红包 ----------

def make_scheduler(e, tick_seconds=30):
    q = type("Q", (), {"sent": [], "enqueue": lambda self, t: self.sent.append(t)})()
    s = RedPacketScheduler(e.store, e.engine, Rng(sequence=[0] * 10), e.engine.log,
                           queue=q, clock=e.clock, tick_seconds=tick_seconds)
    return s, q


def test_redpacket_scheduled_inside_window_and_sent_once(env_factory):
    e = build_env(env_factory, redpacket_total_coins=100,
                  redpacket_piece_count=10,
                  redpacket_window_start_hour=8, redpacket_window_end_hour=12)
    e.clock.t = e.clock.t.replace(hour=7, minute=0)
    s, q = make_scheduler(e)
    assert s.tick(e.clock.t) is None
    date = e.clock.t.date().isoformat()
    pkt = e.store.get_red_packet(e.group, date)
    assert pkt is not None and pkt.status == "scheduled"
    assert pkt.scheduled_at[11:13] == "08"
    e.clock.t = e.clock.t.replace(hour=8, minute=0)
    text = s.tick(e.clock.t)
    assert "群红包" in text
    assert s.tick(e.clock.t) is None
    assert e.store.get_red_packet(e.group, date).status == "open"


def test_redpacket_skipped_after_window(env_factory):
    e = build_env(env_factory)
    e.clock.t = e.clock.t.replace(hour=13, minute=0)
    s, q = make_scheduler(e)
    assert s.tick(e.clock.t) is None
    assert e.store.get_red_packet(e.group, e.clock.t.date().isoformat()) is None


def test_redpacket_not_sent_after_grace_window(env_factory):
    """服务在窗口内没上线，错过宽限期后当天作废，不深夜补发。"""
    e = build_env(env_factory, redpacket_total_coins=100, redpacket_piece_count=10,
                  redpacket_grab_minutes=60)
    e.clock.t = e.clock.t.replace(hour=7, minute=0)
    s, q = make_scheduler(e)
    s.tick(e.clock.t)
    e.clock.t = e.clock.t.replace(hour=14, minute=30)
    assert s.tick(e.clock.t) is None
    date = e.clock.t.date().isoformat()
    assert e.store.get_red_packet(e.group, date).status == "closed"
    assert "过期" in e.send("张三", "抢红包")


def test_redpacket_grab_flow(env_factory):
    e = build_env(env_factory, redpacket_total_coins=100, redpacket_piece_count=2)
    e.clock.t = e.clock.t.replace(hour=7, minute=0)
    e.engine.tracker.key = e.group
    s, q = make_scheduler(e)
    s.tick(e.clock.t)
    e.clock.t = e.clock.t.replace(hour=8, minute=0)
    s.tick(e.clock.t)
    e.send("张三", "抢红包")
    assert coins(e, "张三") > 200
    assert "抢过" in e.send("张三", "抢红包", advance=6)
    e.send("李四", "抢红包")
    assert "抢完" in e.send("王五", "抢红包")


def test_redpacket_expires(env_factory):
    e = build_env(env_factory, redpacket_total_coins=100, redpacket_piece_count=2,
                  redpacket_grab_minutes=60)
    e.clock.t = e.clock.t.replace(hour=7, minute=0)
    e.engine.tracker.key = e.group
    s, q = make_scheduler(e)
    s.tick(e.clock.t)
    e.clock.t = e.clock.t.replace(hour=8, minute=0)
    s.tick(e.clock.t)
    e.clock.advance(minutes=61)
    assert "过期" in e.send("张三", "抢红包")


def test_redpacket_zero_minutes_lasts_all_day(env_factory):
    e = build_env(env_factory, redpacket_total_coins=100, redpacket_piece_count=2,
                  redpacket_grab_minutes=0)
    e.engine.tracker.key = e.group
    e.clock.t = e.clock.t.replace(hour=7, minute=0)
    s, q = make_scheduler(e)
    s.tick(e.clock.t)
    e.clock.t = e.clock.t.replace(hour=8, minute=0)
    text = s.tick(e.clock.t)
    assert "今天抢完即止" in text
    e.clock.t = e.clock.t.replace(hour=20, minute=0)
    assert s.tick(e.clock.t) is None
    date = e.clock.t.date().isoformat()
    assert e.store.get_red_packet(e.group, date).status == "open"
    assert "抢到" in e.send("张三", "抢红包")


def test_redpacket_zero_minutes_closes_previous_day(env_factory):
    e = build_env(env_factory, redpacket_total_coins=100, redpacket_piece_count=2,
                  redpacket_grab_minutes=0)
    e.engine.tracker.key = e.group
    e.clock.t = e.clock.t.replace(hour=7, minute=0)
    s, q = make_scheduler(e)
    s.tick(e.clock.t)
    e.clock.t = e.clock.t.replace(hour=8, minute=0)
    s.tick(e.clock.t)
    day1 = e.clock.t.date().isoformat()
    e.clock.t = (e.clock.t + timedelta(days=1)).replace(hour=0, minute=10)
    s.tick(e.clock.t)
    assert e.store.get_red_packet(e.group, day1).status == "closed"


def test_redpacket_grab_minutes_validation(cfg):
    from game.config import Config, ConfigError
    data = cfg.as_dict()
    Config({**data, "redpacket_grab_minutes": 0})
    with pytest.raises(ConfigError):
        Config({**data, "redpacket_grab_minutes": -1})


def test_redpacket_without_packet(env_factory):
    e = build_env(env_factory)
    assert "还没有红包" in e.send("张三", "抢红包")


# ---------- 连签宝箱与送礼额度 ----------

def test_signin_weekly_bonus(env_factory):
    e = build_env(env_factory, signin_base_reward=10, signin_streak_step=2,
                  signin_max_reward=24, signin_weekly_bonus=777)
    e.send("张三", "你好")
    yesterday = (e.clock.t.date() - timedelta(days=1)).isoformat()
    e.store.set_player_field(e.group, "张三", "last_signin_date", yesterday)
    e.store.set_player_field(e.group, "张三", "signin_streak", 6)
    before = coins(e, "张三")
    reply = e.send("张三", "签到")
    assert "宝箱" in reply and "777" in reply
    assert coins(e, "张三") == before + 22 + 777


def test_gift_spend_daily_counter(env_factory):
    e = build_env(env_factory, gift_daily_spend_limit=60)
    e.send("张三", "你好")
    e.send("张三", "送礼@李四玫瑰")
    today = e.clock.t.date().isoformat()
    assert e.store.get_daily(e.group, today, "张三", "gift_spend") == (1, 10)
    e.send("张三", "送礼@李四玫瑰5")
    reply = e.send("张三", "送礼@李四玫瑰")
    assert "额度不足" in reply


def test_chat_message_awards_no_coins(env):
    env.send("张三", "今天天气不错")
    assert env.store.get_player(env.group, "张三").coins == 200
    today = env.clock.t.date().isoformat()
    assert env.store.get_daily(env.group, today, "张三", "msg")[0] == 1


def test_coins_help_mentions_new_sources(env):
    reply = env.send("张三", "金币系统")
    for word in ("打工", "今日任务", "抢红包", "打劫"):
        assert word in reply
