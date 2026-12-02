# -*- coding: utf-8 -*-
from handwechat_llm.chat_title import normalize_chat_title


def test_fullwidth_count_removed():
    assert normalize_chat_title("测试群聊（2）") == "测试群聊"


def test_halfwidth_count_removed():
    assert normalize_chat_title("测试群聊 (2)") == "测试群聊"


def test_spaces_around_count_removed():
    assert normalize_chat_title("测试群聊 （2）") == "测试群聊"
    assert normalize_chat_title("测试群聊（ 2 ）") == "测试群聊"
    assert normalize_chat_title("  测试群聊（2）  ") == "测试群聊"


def test_multiple_trailing_counts_removed():
    assert normalize_chat_title("测试群聊（2）(3)") == "测试群聊"


def test_fullwidth_digits_removed():
    assert normalize_chat_title("测试群聊（１２）") == "测试群聊"


def test_non_digit_content_kept():
    assert normalize_chat_title("测试群聊（临时）") == "测试群聊（临时）"
    assert normalize_chat_title("测试群聊（12人）") == "测试群聊（12人）"


def test_middle_parentheses_kept():
    assert normalize_chat_title("测试（2）群聊") == "测试（2）群聊"


def test_empty_result_falls_back():
    assert normalize_chat_title("（2）") == "（2）"
    assert normalize_chat_title("") == ""
