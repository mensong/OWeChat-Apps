# -*- coding: utf-8 -*-
"""归一引擎单元测试。"""

from __future__ import annotations

import os
import tempfile
import unittest

from handwechat_dispatch.normalize import ConfigError, Normalizer


def make_normalizer(**overrides) -> Normalizer:
    data = {
        "bot_names": ["小助手", "机器人小助手"],
        "canonical_mention": "@bot",
        "mention": {
            "position": ["prefix", "suffix"],
            "any_name": True,
            "name_pattern": r"^[^\s@]{1,32}$",
            "no_space_split": "suffix",
            "min_command_length": 2,
            "protected_names": [],
        },
        "normalize": {
            "ignore_case": True,
            "fullwidth_to_halfwidth": True,
            "remove_all_spaces": True,
            "strip_trailing_punctuation": True,
            "glyph_confusions": {"enabled": False},
        },
        "commands": {
            "签到": {
                "aliases": ["signin", "checkin", "签 到", "打卡", "qd"],
                "require_bot_mention": False,
            },
            "帮助": {
                "aliases": ["help", "怎么用"],
                "require_bot_mention": True,
            },
        },
        "regex_aliases": [
            {"canonical": "签到", "pattern": r"^签到(?:啦|了|呀)?$"}
        ],
    }
    for key, value in overrides.items():
        if key in ("mention", "normalize") and isinstance(value, dict):
            merged = dict(data[key])
            merged.update(value)
            data[key] = merged
        else:
            data[key] = value
    return Normalizer.from_dict(data)


class NormalizeCommandTest(unittest.TestCase):
    def setUp(self) -> None:
        self.normalizer = make_normalizer()

    def assert_output(
        self, text: str, expected: str, *, changed: bool | None = None
    ) -> None:
        result = self.normalizer.normalize(text)
        self.assertEqual(result.content, expected, msg=f"输入 {text!r}")
        if changed is not None:
            self.assertEqual(result.changed, changed, msg=f"输入 {text!r}")
        return result

    def test_plain_alias(self) -> None:
        result = self.assert_output("signin", "签到", changed=True)
        self.assertEqual(result.command, "签到")
        self.assertFalse(result.addressed)

    def test_ocr_spaces(self) -> None:
        self.assert_output("签 到", "签到")

    def test_case_insensitive(self) -> None:
        self.assert_output("SIGNIN", "签到")

    def test_fullwidth(self) -> None:
        self.assert_output("＠小助手　ｓｉｇｎｉｎ", "@bot 签到")

    def test_trailing_punctuation(self) -> None:
        self.assert_output("签到！", "签到")

    def test_regex_alias(self) -> None:
        self.assert_output("签到啦", "签到")

    def test_canonical_unchanged(self) -> None:
        self.assert_output("签到", "签到", changed=False)

    def test_unknown_unchanged(self) -> None:
        self.assert_output("天气怎么样", "天气怎么样", changed=False)

    def test_require_bot_mention_without_mention(self) -> None:
        self.assert_output("help", "help", changed=False)

    def test_require_bot_mention_with_bot(self) -> None:
        self.assert_output("@小助手 help", "@bot 帮助")

    def test_require_bot_mention_with_other_user(self) -> None:
        self.assert_output("@张三 help", "@张三 help", changed=False)


class NormalizeMentionTest(unittest.TestCase):
    def setUp(self) -> None:
        self.normalizer = make_normalizer()

    def assert_output(
        self, text: str, expected: str, *, changed: bool | None = None
    ):
        result = self.normalizer.normalize(text)
        self.assertEqual(result.content, expected, msg=f"输入 {text!r}")
        if changed is not None:
            self.assertEqual(result.changed, changed, msg=f"输入 {text!r}")
        return result

    def test_prefix_with_space_bot(self) -> None:
        result = self.assert_output("@小助手 signin", "@bot 签到", changed=True)
        self.assertTrue(result.addressed_to_bot)

    def test_prefix_without_space_bot(self) -> None:
        self.assert_output("@小助手signin", "@bot 签到")

    def test_longest_bot_name_wins(self) -> None:
        self.assert_output("@机器人小助手signin", "@bot 签到")

    def test_prefix_with_space_other_user(self) -> None:
        result = self.assert_output("@张三 signin", "@张三 签到")
        self.assertTrue(result.addressed)
        self.assertFalse(result.addressed_to_bot)

    def test_prefix_without_space_other_user(self) -> None:
        self.assert_output("@张三signin", "@张三 签到")

    def test_canonical_command_without_space(self) -> None:
        self.assert_output("@张三签到", "@张三 签到")

    def test_suffix_other_user(self) -> None:
        self.assert_output("signin@张三", "@张三 签到")

    def test_suffix_with_space(self) -> None:
        self.assert_output("signin @张三", "@张三 签到")

    def test_suffix_bot(self) -> None:
        self.assert_output("signin@小助手", "@bot 签到")

    def test_bare_bot_mention(self) -> None:
        self.assert_output("@小助手", "@bot")

    def test_bare_other_mention(self) -> None:
        self.assert_output("@张三", "@张三", changed=False)

    def test_bare_canonical_mention(self) -> None:
        self.assert_output("@bot", "@bot", changed=False)

    def test_unknown_command_bot_mention(self) -> None:
        self.assert_output("@小助手 天气", "@bot 天气")

    def test_unknown_command_other_mention(self) -> None:
        self.assert_output("@张三 天气", "@张三 天气", changed=False)

    def test_canonical_form_is_idempotent(self) -> None:
        self.assert_output("@bot 签到", "@bot 签到", changed=False)

    def test_other_user_form_is_idempotent(self) -> None:
        self.assert_output("@张三 签到", "@张三 签到", changed=False)

    def test_regex_alias_with_mention(self) -> None:
        self.assert_output("@张三 签到啦", "@张三 签到")


class NormalizeOptionsTest(unittest.TestCase):
    def test_any_name_false_ignores_other_users(self) -> None:
        normalizer = make_normalizer(mention={"any_name": False})
        self.assertEqual(normalizer.normalize("@张三 signin").content, "@张三 signin")
        self.assertEqual(normalizer.normalize("@小助手 signin").content, "@bot 签到")

    def test_no_space_split_off(self) -> None:
        normalizer = make_normalizer(mention={"no_space_split": "off"})
        self.assertEqual(normalizer.normalize("@张三signin").content, "@张三signin")
        self.assertEqual(normalizer.normalize("@小助手signin").content, "@bot 签到")

    def test_no_space_split_bot_only(self) -> None:
        normalizer = make_normalizer(mention={"no_space_split": "bot_only"})
        self.assertEqual(normalizer.normalize("@张三signin").content, "@张三signin")
        self.assertEqual(normalizer.normalize("@小助手signin").content, "@bot 签到")

    def test_protected_names_skip_suffix_split(self) -> None:
        normalizer = make_normalizer(mention={"protected_names": ["小签到"]})
        self.assertEqual(normalizer.normalize("@小签到").content, "@小签到")

    def test_min_command_length(self) -> None:
        normalizer = make_normalizer(mention={"min_command_length": 3})
        self.assertEqual(normalizer.normalize("@张三qd").content, "@张三qd")
        self.assertEqual(normalizer.normalize("@张三signin").content, "@张三 签到")

    def test_suffix_position_only(self) -> None:
        normalizer = make_normalizer(mention={"position": ["suffix"]})
        self.assertEqual(normalizer.normalize("@小助手 signin").content, "@小助手 signin")
        self.assertEqual(normalizer.normalize("signin@小助手").content, "@bot 签到")

    def test_empty_input(self) -> None:
        result = make_normalizer().normalize("   ")
        self.assertFalse(result.changed)

    def test_extra_raw_is_truncated(self) -> None:
        result = make_normalizer().normalize("@小助手 " + "x" * 5000)
        self.assertTrue(result.changed)
        extra = result.to_extra()
        self.assertLessEqual(len(extra["raw"]), 201)
        self.assertTrue(extra["raw_truncated"])


class NormalizeOcrConfusionsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.normalizer = make_normalizer(
            commands={"打劫": {"aliases": [], "require_bot_mention": False}},
            normalize={"ocr_confusions": {"劫": ["韧"]}},
            regex_aliases=[],
        )

    def test_confused_command_without_space(self) -> None:
        result = self.normalizer.normalize("@白面馒头打韧")
        self.assertEqual(result.content, "@白面馒头 打劫")
        self.assertEqual(result.command, "打劫")

    def test_confused_command_with_space(self) -> None:
        self.assertEqual(
            self.normalizer.normalize("@白面馒头 打韧").content,
            "@白面馒头 打劫",
        )

    def test_confused_command_suffix_mention(self) -> None:
        self.assertEqual(
            self.normalizer.normalize("打韧@白面馒头").content,
            "@白面馒头 打劫",
        )

    def test_confusion_applies_to_aliases(self) -> None:
        normalizer = make_normalizer(
            commands={"签到": {"aliases": ["打卡"], "require_bot_mention": False}},
            normalize={"ocr_confusions": {"卡": ["卞"]}},
            regex_aliases=[],
        )
        self.assertEqual(normalizer.normalize("打卞").content, "签到")

    def test_confusion_variant_conflict_raises(self) -> None:
        with self.assertRaises(ConfigError):
            make_normalizer(
                commands={
                    "甲": {"aliases": ["劫"]},
                    "乙": {"aliases": ["韧"]},
                },
                normalize={"ocr_confusions": {"劫": ["韧"]}},
                regex_aliases=[],
            )

    def test_invalid_confusions_raise(self) -> None:
        for invalid in ({"劫": "韧"}, [], {"劫": []}, {"": ["韧"]}):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ConfigError):
                    make_normalizer(normalize={"ocr_confusions": invalid})


class NormalizeGlyphConfusionsTest(unittest.TestCase):
    def write_table(self, rows: list[str]) -> str:
        handle = tempfile.NamedTemporaryFile(
            "w", suffix=".tsv", delete=False, encoding="utf-8", newline=""
        )
        handle.write("\n".join(rows) + "\n")
        handle.close()
        self.addCleanup(os.unlink, handle.name)
        return handle.name

    def make_normalizer_with_table(
        self, rows: list[str], **glyph
    ) -> Normalizer:
        options = {
            "enabled": True,
            "data_path": self.write_table(rows),
            "min_score": 0.87,
            "max_targets": 3,
        }
        options.update(glyph)
        return make_normalizer(normalize={"glyph_confusions": options})

    def test_glyph_variant_matches(self) -> None:
        normalizer = self.make_normalizer_with_table(
            ["签\t莶\t0.9000", "到\t刭\t0.9000"]
        )
        self.assertEqual(normalizer.normalize("莶到").content, "签到")
        self.assertEqual(normalizer.normalize("签刭").content, "签到")

    def test_glyph_variant_with_mention(self) -> None:
        normalizer = self.make_normalizer_with_table(
            ["签\t莶\t0.9000", "到\t刭\t0.9000"]
        )
        self.assertEqual(
            normalizer.normalize("@白面馒头莶刭").content,
            "@白面馒头 签到",
        )

    def test_min_score_filters(self) -> None:
        normalizer = self.make_normalizer_with_table(
            ["签\t莶\t0.9000"], min_score=0.95
        )
        self.assertFalse(normalizer.normalize("莶到").changed)

    def test_max_targets_limits(self) -> None:
        rows = ["签\t莶\t0.9500", "签\t筌\t0.9400"]
        normalizer = self.make_normalizer_with_table(rows, max_targets=1)
        self.assertEqual(normalizer.normalize("莶到").content, "签到")
        self.assertFalse(normalizer.normalize("筌到").changed)

    def test_max_variants_limits(self) -> None:
        normalizer = self.make_normalizer_with_table(
            ["签\t莶\t0.9000"], max_variants=1
        )
        self.assertFalse(normalizer.normalize("莶到").changed)

    def test_auto_conflict_is_skipped(self) -> None:
        normalizer = make_normalizer(
            commands={"莶到": {"aliases": []}, "签到": {"aliases": []}},
            normalize={
                "glyph_confusions": {
                    "enabled": True,
                    "data_path": self.write_table(["签\t莶\t0.9000"]),
                    "min_score": 0.87,
                }
            },
            regex_aliases=[],
        )
        self.assertTrue(normalizer.warnings)
        self.assertEqual(normalizer.normalize("莶到").content, "莶到")

    def test_bundled_table(self) -> None:
        normalizer = make_normalizer(
            normalize={"glyph_confusions": {"enabled": True}}
        )
        self.assertEqual(normalizer.normalize("签刭").content, "签到")
        self.assertEqual(normalizer.normalize("@张三莶到").content, "@张三 签到")

    def test_missing_table_raises(self) -> None:
        with self.assertRaises(ConfigError):
            make_normalizer(
                normalize={
                    "glyph_confusions": {
                        "enabled": True,
                        "data_path": os.path.join(
                            tempfile.gettempdir(), "missing-glyph-table.tsv"
                        ),
                    }
                }
            )

    def test_invalid_options_raise(self) -> None:
        invalid = [
            [],
            {"unknown": 1},
            {"enabled": "yes"},
            {"min_score": 2},
            {"max_targets": 0},
            {"max_variants": 0},
        ]
        for value in invalid:
            with self.subTest(value=value):
                with self.assertRaises(ConfigError):
                    make_normalizer(normalize={"glyph_confusions": value})


class KeywordReplaceTest(unittest.TestCase):
    def make(self, **overrides) -> Normalizer:
        return make_normalizer(
            keyword_replace={
                "陈瓜瓜": ["陈瓜V瓜", "陈瓜v瓜", "陈瓜VLL", "陈瓜vLL"],
            },
            **overrides,
        )

    def test_prefix_mention(self) -> None:
        result = self.make().normalize("@陈瓜V瓜 签到")
        self.assertEqual(result.content, "@陈瓜瓜 签到")
        self.assertTrue(result.changed)
        self.assertTrue(result.keyword_replaced)

    def test_suffix_mention(self) -> None:
        result = self.make().normalize("签到@陈瓜v瓜")
        self.assertEqual(result.content, "@陈瓜瓜 签到")
        self.assertTrue(result.keyword_replaced)

    def test_no_space_mention(self) -> None:
        result = self.make().normalize("@陈瓜VLL签到")
        self.assertEqual(result.content, "@陈瓜瓜 签到")

    def test_glued_unknown_command(self) -> None:
        result = self.make().normalize("@陈瓜V瓜调教")
        self.assertEqual(result.content, "@陈瓜瓜调教")
        self.assertTrue(result.changed)

    def test_glued_unknown_command_lower(self) -> None:
        result = self.make().normalize("@陈瓜v瓜调教")
        self.assertEqual(result.content, "@陈瓜瓜调教")

    def test_fullwidth_variant(self) -> None:
        result = self.make().normalize("@陈瓜Ｖ瓜 签到")
        self.assertEqual(result.content, "@陈瓜瓜 签到")

    def test_mention_only(self) -> None:
        result = self.make().normalize("@陈瓜vLL")
        self.assertEqual(result.content, "@陈瓜瓜")
        self.assertTrue(result.changed)

    def test_unknown_command_keeps_text(self) -> None:
        result = self.make().normalize("@陈瓜V瓜 今天天气不错")
        self.assertEqual(result.content, "@陈瓜瓜 今天天气不错")
        self.assertEqual(result.reason, "command-unknown")

    def test_plain_text_replaced(self) -> None:
        result = self.make().normalize("陈瓜V瓜 今天天气不错")
        self.assertEqual(result.content, "陈瓜瓜 今天天气不错")
        self.assertTrue(result.changed)

    def test_all_occurrences_replaced(self) -> None:
        result = self.make().normalize("陈瓜V瓜和陈瓜v瓜")
        self.assertEqual(result.content, "陈瓜瓜和陈瓜瓜")

    def test_unknown_name_untouched(self) -> None:
        result = self.make().normalize("@王五 签到")
        self.assertEqual(result.content, "@王五 签到")
        self.assertFalse(result.keyword_replaced)

    def test_replace_keywords(self) -> None:
        normalizer = self.make()
        self.assertEqual(normalizer.replace_keywords("陈瓜V瓜"), "陈瓜瓜")
        self.assertEqual(normalizer.replace_keywords("王五"), "王五")
        self.assertEqual(normalizer.replace_keywords(""), "")


class NormalizerConfigTest(unittest.TestCase):
    def test_alias_collision_raises(self) -> None:
        with self.assertRaises(ConfigError):
            make_normalizer(
                commands={
                    "签到": {"aliases": ["help"]},
                    "帮助": {"aliases": ["help"]},
                }
            )

    def test_unknown_field_raises(self) -> None:
        with self.assertRaises(ConfigError):
            make_normalizer(unknown_field=True)

    def test_empty_commands_raises(self) -> None:
        with self.assertRaises(ConfigError):
            make_normalizer(commands={})

    def test_invalid_regex_raises(self) -> None:
        with self.assertRaises(ConfigError):
            make_normalizer(regex_aliases=[{"canonical": "签到", "pattern": "("}])

    def test_regex_for_unknown_command_raises(self) -> None:
        with self.assertRaises(ConfigError):
            make_normalizer(
                regex_aliases=[{"canonical": "不存在", "pattern": "^x$"}]
            )

    def test_invalid_canonical_mention_raises(self) -> None:
        with self.assertRaises(ConfigError):
            make_normalizer(canonical_mention="bot")

    def test_invalid_no_space_split_raises(self) -> None:
        with self.assertRaises(ConfigError):
            make_normalizer(mention={"no_space_split": "always"})

    def test_keyword_replace_conflict_raises(self) -> None:
        with self.assertRaises(ConfigError):
            make_normalizer(
                keyword_replace={
                    "陈瓜瓜": ["陈瓜V瓜"],
                    "李四": ["陈瓜v瓜"],
                }
            )

    def test_keyword_variant_equals_canonical_raises(self) -> None:
        with self.assertRaises(ConfigError):
            make_normalizer(keyword_replace={"陈瓜瓜": ["陈瓜瓜"]})

    def test_keyword_fullwidth_conflict_raises(self) -> None:
        with self.assertRaises(ConfigError):
            make_normalizer(
                keyword_replace={
                    "陈瓜瓜": ["陈瓜V瓜"],
                    "李四": ["陈瓜Ｖ瓜"],
                }
            )

    def test_keyword_variant_inside_canonical_raises(self) -> None:
        with self.assertRaises(ConfigError):
            make_normalizer(keyword_replace={"陈瓜瓜": ["陈瓜"]})

    def test_keyword_replace_non_list_raises(self) -> None:
        with self.assertRaises(ConfigError):
            make_normalizer(keyword_replace={"陈瓜瓜": 1})

    def test_empty_keyword_variant_raises(self) -> None:
        with self.assertRaises(ConfigError):
            make_normalizer(keyword_replace={"陈瓜瓜": [""]})


if __name__ == "__main__":
    unittest.main()
