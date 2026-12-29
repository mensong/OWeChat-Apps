# -*- coding: utf-8 -*-
import json

import pytest

from handwechat_llm.config import ConfigError, config_from_dict, load_config


def _base(**overrides):
    data = {
        "gateway": {
            "url": "ws://127.0.0.1:8100/api/v1/gateway/ws/app",
            "app_id": "llm-chat",
            "token": "t",
        },
        "bot": {"names": ["饭人休闲传"], "system_prompt": "人格"},
        "llm": {"base_url": "https://llm.local", "model": "m", "api_key": "k"},
    }
    data.update(overrides)
    return data


def test_defaults_and_rules(tmp_path):
    config = config_from_dict(_base(), tmp_path)
    assert config.gateway.rules == ()
    assert config.memory.enabled is False
    assert config.memory.base_url == "http://127.0.0.1:8102"
    assert config.memory.max_messages == 80
    assert config.memory.max_chars == 6000
    assert config.llm.endpoint == "https://llm.local/v1/chat/completions"
    assert config.llm.api_key == "k"
    assert config.llm.enable_thinking is False


def test_env_overrides_api_key(tmp_path):
    config = config_from_dict(
        _base(), tmp_path, env={"LLM_API_KEY": "from-env"}
    )
    assert config.llm.api_key == "from-env"


def test_enable_thinking_override(tmp_path):
    data = _base()
    data["llm"]["enable_thinking"] = True
    config = config_from_dict(data, tmp_path)
    assert config.llm.enable_thinking is True


def test_missing_names_rejected(tmp_path):
    data = _base()
    data["bot"] = {"names": []}
    with pytest.raises(ConfigError):
        config_from_dict(data, tmp_path)


def test_invalid_app_id_rejected(tmp_path):
    data = _base()
    data["gateway"] = {"url": "ws://127.0.0.1:8100", "app_id": ""}
    with pytest.raises(ConfigError):
        config_from_dict(data, tmp_path)


def test_memory_requires_http_url_when_enabled(tmp_path):
    data = _base(
        memory={"enabled": True, "base_url": "127.0.0.1:8102"}
    )
    with pytest.raises(ConfigError):
        config_from_dict(data, tmp_path)


def test_memory_parsed(tmp_path):
    data = _base(
        memory={
            "enabled": True,
            "base_url": "http://127.0.0.1:8102",
            "token": "t",
            "timeout_seconds": 0.5,
            "max_messages": 20,
            "max_chars": 1200,
            "include_summary": False,
        }
    )
    memory = config_from_dict(data, tmp_path).memory
    assert memory.enabled is True
    assert memory.token == "t"
    assert memory.timeout_seconds == 0.5
    assert memory.max_messages == 20
    assert memory.max_chars == 1200
    assert memory.include_summary is False


def test_load_config_reads_utf8_sig(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps(_base(), ensure_ascii=False), encoding="utf-8-sig"
    )
    config = load_config(path)
    assert config.bot.names == ("饭人休闲传",)


def test_explicit_empty_rules_kept(tmp_path):
    data = _base()
    data["gateway"]["rules"] = []
    config = config_from_dict(data, tmp_path)
    assert config.gateway.rules == ()


def test_reply_prefix_default_and_override(tmp_path):
    assert config_from_dict(_base(), tmp_path).reply.prefix == "AI:"
    data = _base(reply={"prefix": ""})
    assert config_from_dict(data, tmp_path).reply.prefix == ""
    data = _base(reply={"prefix": "Bot:"})
    assert config_from_dict(data, tmp_path).reply.prefix == "Bot:"


def _write_persona(directory, filename, name, description, prompt, default=False):
    directory.mkdir(parents=True, exist_ok=True)
    header = f"---\nname: {name}\ndescription: {description}\n"
    if default:
        header += "default: true\n"
    header += "---\n\n"
    (directory / filename).write_text(
        header + prompt + "\n", encoding="utf-8", newline="\n"
    )


def test_personas_loaded_from_dir(tmp_path):
    personas_dir = tmp_path / "personas"
    _write_persona(personas_dir, "a.md", "助手", "简介A", "提示A", default=True)
    _write_persona(personas_dir, "b.md", "软妹", "简介B", "提示B")
    data = _base()
    data["bot"]["persona_dir"] = "personas"
    bot = config_from_dict(data, tmp_path).bot
    assert [p.name for p in bot.personas] == ["助手", "软妹"]
    assert bot.default_persona == "助手"
    assert bot.personas[1].description == "简介B"
    assert bot.personas[1].prompt == "提示B"


def test_persona_default_falls_back_to_first(tmp_path):
    personas_dir = tmp_path / "personas"
    _write_persona(personas_dir, "a.md", "助手", "简介A", "提示A")
    _write_persona(personas_dir, "b.md", "软妹", "简介B", "提示B")
    data = _base()
    data["bot"]["persona_dir"] = "personas"
    assert config_from_dict(data, tmp_path).bot.default_persona == "助手"


def test_persona_dir_missing_rejected(tmp_path):
    data = _base()
    data["bot"]["persona_dir"] = "nope"
    with pytest.raises(ConfigError):
        config_from_dict(data, tmp_path)


def test_duplicate_persona_names_rejected(tmp_path):
    personas_dir = tmp_path / "personas"
    _write_persona(personas_dir, "a.md", "助手", "简介A", "提示A")
    _write_persona(personas_dir, "b.md", "助手", "简介B", "提示B")
    data = _base()
    data["bot"]["persona_dir"] = "personas"
    with pytest.raises(ConfigError):
        config_from_dict(data, tmp_path)


def test_persona_without_frontmatter_rejected(tmp_path):
    personas_dir = tmp_path / "personas"
    personas_dir.mkdir()
    (personas_dir / "bad.md").write_text("没有头部的人格", encoding="utf-8")
    data = _base()
    data["bot"]["persona_dir"] = "personas"
    with pytest.raises(ConfigError):
        config_from_dict(data, tmp_path)


def test_legacy_system_prompt_used_without_personas(tmp_path):
    bot = config_from_dict(_base(), tmp_path).bot
    assert bot.personas[0].name == "默认人格"
    assert bot.personas[0].prompt == "人格"
    assert bot.default_persona == "默认人格"


def test_persona_state_file_relative_to_base(tmp_path):
    data = _base()
    data["bot"]["state_file"] = "state/persona.json"
    bot = config_from_dict(data, tmp_path).bot
    assert bot.persona_state_path == tmp_path / "state" / "persona.json"
