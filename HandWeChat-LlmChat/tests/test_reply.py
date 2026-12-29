# -*- coding: utf-8 -*-
from handwechat_llm.reply import split_reply, strip_decorations, strip_prefix


def test_short_reply_unchanged():
    assert split_reply("你好呀", 100) == ["你好呀"]


def test_empty_reply():
    assert split_reply("", 100) == []
    assert split_reply("   \n ", 100) == []


def test_paragraph_split_respects_limit():
    text = "\n".join(f"第{i}段" + "内容" * 30 for i in range(5))
    chunks = split_reply(text, 100)
    assert len(chunks) > 1
    assert all(len(chunk) <= 100 for chunk in chunks)
    assert "".join(chunk.replace("\n", "") for chunk in chunks) == text.replace(
        "\n", ""
    )


def test_long_sentence_hard_split():
    text = "啊" * 250
    chunks = split_reply(text, 100)
    assert [len(chunk) for chunk in chunks] == [100, 100, 50]
    assert "".join(chunks) == text


def test_sentence_boundary_preferred():
    text = "第一句话。" * 40
    chunks = split_reply(text, 100)
    assert all(len(chunk) <= 100 for chunk in chunks)
    assert all(chunk.endswith("。") for chunk in chunks)


def test_strip_prefix_removes_repeats():
    assert strip_prefix("AI: AI: 正文", "AI:") == "正文"
    assert strip_prefix("ai：正文", "AI:") == "正文"
    assert strip_prefix("正文 AI: 尾巴", "AI:") == "正文 AI: 尾巴"
    assert strip_prefix("AI: 正文", "") == "AI: 正文"


def test_strip_decorations_removes_tags():
    assert strip_decorations("[机器人:social-game] AI 毒鸡汤", "AI:") == "AI 毒鸡汤"
    assert strip_decorations("AI: [@张三] 你好", "AI:") == "你好"
    assert strip_decorations("AI: AI: AI: 正文", "AI:") == "正文"
    assert strip_decorations("  正文", "AI:") == "正文"
