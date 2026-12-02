# -*- coding: utf-8 -*-
from handwechat_llm.trigger import find_bot_mention

NAMES = ("饭人休闲传",)


def test_plain_mention():
    matched, prompt = find_bot_mention("@饭人休闲传 你好", NAMES)
    assert matched is True
    assert prompt == "你好"


def test_fullwidth_and_spaced_mention():
    assert find_bot_mention("＠饭人休闲传 在吗", NAMES) == (True, "在吗")
    assert find_bot_mention("@ 饭人休闲传 在吗", NAMES) == (True, "在吗")
    assert find_bot_mention("@　饭人休闲传　在吗", NAMES) == (True, "在吗")
    assert find_bot_mention("@ 饭人休闲传 在吗", NAMES) == (True, "在吗")
    assert find_bot_mention("@​饭人休闲传 在吗", NAMES) == (True, "在吗")


def test_mention_in_middle():
    matched, prompt = find_bot_mention("请问 @饭人休闲传 这个怎么弄", NAMES)
    assert matched is True
    assert prompt == "请问 这个怎么弄"


def test_empty_prompt():
    assert find_bot_mention("@饭人休闲传", NAMES) == (True, "")
    assert find_bot_mention("@饭人休闲传   ", NAMES) == (True, "")


def test_no_mention():
    assert find_bot_mention("大家 @张三 看一下", NAMES) == (
        False,
        "大家 @张三 看一下",
    )
    assert find_bot_mention("", NAMES) == (False, "")


def test_longest_alias_wins():
    names = ("助手", "AI助手")
    matched, prompt = find_bot_mention("@AI助手 你好", names)
    assert matched is True
    assert prompt == "你好"


def test_repeated_mentions_removed():
    matched, prompt = find_bot_mention(
        "@饭人休闲传 你好 @饭人休闲传 再说一次", NAMES
    )
    assert matched is True
    assert prompt == "你好 再说一次"


def test_newlines_preserved():
    matched, prompt = find_bot_mention("@饭人休闲传 第一行\n第二行", NAMES)
    assert matched is True
    assert prompt == "第一行\n第二行"
