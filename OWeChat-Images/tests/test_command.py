# -*- coding: utf-8 -*-
"""@机器人名看图 命令识别测试。"""

from image_reply.command import is_command, normalize


def test_exact_command():
    assert is_command("@bot看图", ["bot"], "看图")


def test_spaces_are_ignored():
    assert is_command("@bot 看图", ["bot"], "看图")
    assert is_command(" @ bot \n 看 图 ", ["bot"], "看图")


def test_fullwidth_at_and_space():
    assert is_command("＠bot　看图", ["bot"], "看图")


def test_multiple_bot_names():
    assert is_command("@小助手看图", ["bot", "小助手"], "看图")


def test_requires_at_and_bot_name():
    assert not is_command("看图", ["bot"], "看图")
    assert not is_command("@other看图", ["bot"], "看图")
    assert not is_command("@看图", ["bot"], "看图")


def test_rejects_extra_text():
    assert not is_command("@bot看图吗", ["bot"], "看图")
    assert not is_command("请看图", ["bot"], "看图")
    assert not is_command("@bot", ["bot"], "看图")


def test_empty_inputs():
    assert not is_command("", ["bot"], "看图")
    assert not is_command("@bot看图", [], "看图")
    assert not is_command("@bot看图", ["bot"], "")


def test_normalize():
    assert normalize(" ＠bot\t看图 ") == "@bot看图"
