"""限频测试。"""
from __future__ import annotations

from stock_game.rate_limit import RateLimiter


def test_one_message_per_second():
    limiter = RateLimiter()
    assert limiter.allow("群", "张三", now=0.0) is True
    assert limiter.allow("群", "张三", now=0.5) is False
    assert limiter.allow("群", "张三", now=1.0) is True


def test_different_users_and_groups_are_independent():
    limiter = RateLimiter()
    assert limiter.allow("群A", "张三", now=0.0) is True
    assert limiter.allow("群B", "张三", now=0.0) is True
    assert limiter.allow("群A", "李四", now=0.0) is True
