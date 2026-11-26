"""Промпты агента (spec 001, задача 7а, ADR 0008)."""
import pytest

from architect.core.prompts import COMMANDS, load_prompt
from architect.core.gateway import find


@pytest.mark.parametrize("command", COMMANDS)
def test_no_claude_code_leftovers(command):
    text = load_prompt(command)
    assert "$ARGUMENTS" not in text            # вход агента — сообщение пользователя
    assert "--silent" not in text and "/analyze-current" not in text and "/validate" not in text  # навыков Claude Code нет


@pytest.mark.parametrize("command", COMMANDS)
def test_prompt_text_has_nothing_the_masker_would_touch(command):
    # системный промпт маскируется как всё остальное; примеры в нём не должны превращаться в заглушки
    assert find(load_prompt(command)) == []


def test_increment_is_propose_only():
    text = load_prompt("increment")
    assert "Файлы проекта не изменяются" in text and "Не пиши, не изменяй и не удаляй файлы" in text
    for interactive in ("Дождись", "восстанови файлы", "Откат изменений", "retry_count", "Введите 1 или 2"):
        assert interactive not in text, f"в режиме агента остался интерактивный шаг: {interactive}"


def test_increment_keeps_formats_and_tags():
    text = load_prompt("increment")
    for kept in ("Шаблон таблицы", "Структура сводки", "structurizr/domains/<название softwareSystem>/model.dsl",
                 '"New"', '"Changed"', "## DSL-блоки", "architect validate"):
        assert kept in text


def test_validate_calls_mcp_validate_with_path():
    assert "`validate` с параметром `path` = `structurizr/workspace.dsl`" in load_prompt("validate")


@pytest.mark.parametrize("command", ["analyze", "increment"])
def test_commands_that_need_the_structure_read_it_with_read_dsl(command):
    text = load_prompt(command)
    assert "`read_dsl` с параметром `path` = `structurizr/workspace.dsl`" in text
    assert "ответа MCP извлеки" not in text and "`inspect` с параметром" not in text   # inspect структуры не возвращает


def test_claude_code_front_matter_is_stripped_but_body_kept():
    text = load_prompt("requirements")
    assert not text.startswith("---") and "name: requirements-analyst" not in text
    assert text.startswith("# Requirements Analyst")


def test_front_matter_stripping_leaves_other_prompts_alone(tmp_path):
    (tmp_path / "validate.md").write_text("# Заголовок\n\n---\n\nтело\n", encoding="utf-8")
    assert load_prompt("validate", prompts_dir=tmp_path) == "# Заголовок\n\n---\n\nтело\n"
