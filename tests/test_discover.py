"""Команда discover: первичное построение модели по коду проекта (spec 006, ADR 0018)."""
import pytest

from architect.cli.config import load_config
from architect.core import prompts, styles
from architect.core.config import ConfigError


def test_discover_is_a_host_only_command():
    assert "discover" in prompts.COMMANDS and "discover" not in prompts.AGENT_COMMANDS


def test_discover_prompt_takes_tags_and_styles_from_the_dictionary():
    text = prompts.load_prompt("discover")
    dictionary = styles.load_dictionary()
    assert "{{" not in text
    assert dictionary.render_styles_dsl().rstrip("\n") in text
    for tag, kind in dictionary.kinds.items():
        if kind.applies == "container":
            assert f"`{tag}`" in text


def test_a_tag_added_to_the_dictionary_reaches_the_prompt(tmp_path, monkeypatch):
    copy = tmp_path / "dictionary.yaml"
    original = styles.DEFAULT_DICTIONARY.read_text(encoding="utf-8")
    copy.write_text(original.replace("kind:\n", 'kind:\n  Queue: {applies: container, style: {shape: Pipe}}\n', 1), encoding="utf-8")
    monkeypatch.setattr(prompts, "load_dictionary", lambda: styles.load_dictionary(copy))
    text = prompts.load_prompt("discover")
    assert "`Queue`" in text and 'element "Queue"' in text


def test_discover_prompt_keeps_the_safety_rules():
    text = prompts.load_prompt("discover")
    for kept in ("`structurizr/workspace.dsl` уже существует", "**только** внутри `structurizr/`",
                 "`scan` с параметром `path` = `.`", "Не додумывай",
                 "`validate` с параметром `path` = `structurizr/workspace.dsl`"):
        assert kept in text


def test_routes_do_not_accept_host_only_commands(tmp_path):
    path = tmp_path / "architect.yaml"
    path.write_text("default_model: m\nroutes:\n  discover:\n    model: x\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="Неизвестная команда"):
        load_config(path)
