"""退婚与强行退婚测试。"""
from game.util import fmt_iso


def coins(env, name):
    return env.store.get_player(env.group, name).coins


def spouse(env, name):
    return env.store.get_player(env.group, name).spouse


def marry(env, a="张三", b="李四"):
    env.rng.set_sequence([1.0, 0.5])  # 彩礼系数 1.0，不触发直接成婚
    env.send(a, f"求婚@{b}")
    env.send(b, "同意")


def test_divorce_requires_consent_and_refunds_half(env):
    env.send("张三", "你好")
    env.send("李四", "你好")
    marry(env)
    assert coins(env, "张三") == 195 and coins(env, "李四") == 205
    env.clock.advance(hours=3)
    reply = env.send("张三", "退婚")
    assert reply.startswith("@李四") and "50%" in reply and "3 金币" in reply
    assert env.store.get_divorce_request(env.group, "李四").requester == "张三"

    reply = env.send("李四", "同意")
    assert "婚姻已结束" in reply
    assert coins(env, "张三") == 198 and coins(env, "李四") == 202
    assert spouse(env, "张三") is None and spouse(env, "李四") is None
    assert env.store.get_divorce_request(env.group, "李四") is None


def test_divorce_alias_lihun(env):
    marry(env)
    env.clock.advance(hours=3)
    assert env.send("李四", "离婚").startswith("@张三")


def test_divorce_rejected_keeps_marriage(env):
    marry(env)
    env.clock.advance(hours=3)
    env.send("张三", "退婚")
    reply = env.send("李四", "拒绝")
    assert "拒绝" in reply and "婚姻继续" in reply
    assert spouse(env, "张三") == "李四"
    assert coins(env, "李四") == 205


def test_divorce_blocked_before_min_hours(env):
    marry(env)
    reply = env.send("张三", "退婚")
    assert "结婚满 2 小时" in reply
    assert env.store.get_divorce_request(env.group, "李四") is None


def test_divorce_request_not_duplicated(env):
    marry(env)
    env.clock.advance(hours=3)
    env.send("张三", "退婚")
    assert "提过退婚" in env.send("张三", "退婚", advance=6)


def test_divorce_daily_limit(env_factory):
    e = env_factory(divorce_max_per_day=1)
    e.send("张三", "你好")
    e.send("李四", "你好")
    marry(e)
    e.clock.advance(hours=3)
    e.send("张三", "退婚")
    e.send("李四", "拒绝")
    reply = e.send("张三", "退婚", advance=6)
    assert "退婚次数已用完" in reply


def test_divorce_request_expires(env):
    marry(env)
    env.clock.advance(hours=3)
    env.send("张三", "退婚")
    env.clock.advance(minutes=11)
    reply = env.send("李四", "同意")
    assert "没有待处理的求婚或退婚请求" in reply
    assert spouse(env, "李四") == "张三"


def test_divorce_insufficient_refund(env):
    marry(env)
    env.store.adjust_coins(env.group, "李四", -204, "test", None,
                           fmt_iso(env.clock.t))
    env.clock.advance(hours=3)
    env.send("张三", "退婚")
    reply = env.send("李四", "同意")
    assert "需要退还彩礼" in reply
    assert spouse(env, "李四") == "张三"


def test_force_divorce_refunds_all_and_pays_fee(env_factory):
    e = env_factory(initial_coins=1000, divorce_force_fee=100)
    e.send("张三", "你好")
    e.send("李四", "你好")
    marry(e)
    # 彩礼 5：张三 995，李四 1005
    e.clock.advance(hours=3)
    reply = e.send("张三", "强行退婚")
    assert "强行结束" in reply
    assert coins(e, "张三") == 900 and coins(e, "李四") == 1100
    assert spouse(e, "张三") is None and spouse(e, "李四") is None


def test_force_divorce_by_receiver_pays_refund_and_fee(env):
    marry(env)
    env.clock.advance(hours=3)
    reply = env.send("李四", "强行退婚")
    assert "分手费" in reply
    # 李四 需要退回全部彩礼 5 并支付分手费 500，余额 205 不够
    assert "不够" in reply or "当前 205" in reply
    assert spouse(env, "李四") == "张三"


def test_force_divorce_cancels_pending_request(env_factory):
    e = env_factory(initial_coins=2000)
    e.send("张三", "你好")
    e.send("李四", "你好")
    marry(e)
    e.clock.advance(hours=3)
    e.send("张三", "退婚")
    e.send("张三", "强行退婚", advance=6)
    assert spouse(e, "李四") is None
    assert e.store.get_divorce_request(e.group, "李四") is None


def test_marriage_help_lists_divorce(env):
    reply = env.send("张三", "结婚系统")
    assert "退婚" in reply and "强行退婚" in reply


# ---------- 查看配偶与夫妻榜 ----------

def test_my_spouse_unmarried(env):
    env.send("张三", "你好")
    assert "目前未婚" in env.send("张三", "我的配偶")


def test_my_spouse_after_marriage(env):
    env.send("张三", "你好")
    env.send("李四", "你好")
    marry(env)
    reply = env.send("张三", "我的配偶")
    assert "配偶：李四" in reply
    assert "彩礼：5 金币" in reply
    assert "结婚时间" in reply
    # @人名查询
    reply = env.send("王五", "@李四我的配偶")
    assert "李四 的配偶：张三" in reply


def test_couple_rank_lists_each_pair_once(env):
    env.send("张三", "你好")
    env.send("李四", "你好")
    env.send("王五", "你好")
    env.send("赵六", "你好")
    marry(env)
    env.rng.set_sequence([0.1, 0.5])  # 王五 彩礼 魅力 10 × 0.5 × 0.1 → 最低 1
    env.send("王五", "求婚@赵六")
    env.send("赵六", "同意")
    reply = env.send("钱七", "夫妻榜")
    assert "夫妻榜 TOP10" in reply
    assert "张三 - 李四（彩礼 5）" in reply
    assert "王五 - 赵六" in reply
    assert reply.count("李四") == 1


def test_couple_rank_empty(env):
    env.send("张三", "你好")
    assert "暂无数据" in env.send("张三", "夫妻榜")


def test_my_spouse_after_divorce(env):
    marry(env)
    env.clock.advance(hours=3)
    env.send("张三", "退婚")
    env.send("李四", "同意")
    assert "目前未婚" in env.send("张三", "我的配偶")


def test_list_players_includes_spouse(env):
    marry(env)
    rows = {r["name"]: r for r in env.store.list_players(env.group)}
    assert rows["张三"]["spouse"] == "李四"
    assert rows["李四"]["spouse"] == "张三"
