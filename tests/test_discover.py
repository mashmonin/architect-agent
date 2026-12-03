"""Команда discover: первичное построение модели по коду проекта (spec 006, ADR 0018)."""
import re

import pytest

from architect.cli.config import load_config
from architect.core import prompts, styles
from architect.core.config import PACKAGE_DIR, ConfigError
from architect.core.structure import parser_for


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


def test_discover_report_tells_how_to_open_the_diagrams():
    text = prompts.load_prompt("discover")
    for kept in ("## Как посмотреть диаграммы", "docker-compose.override.yml", "docker compose up -d",
                 "/workspace/<номер>/diagrams", "Сами настройки просмотрщика не изменяй"):
        assert kept in text
    example = (PACKAGE_DIR.parents[1] / "examples/viewer/docker-compose.yml").read_text(encoding="utf-8")
    assert "8083:" in example   # порт в подсказке совпадает с настоящим просмотрщиком


def test_discover_requires_evidence_and_a_self_check():
    text = prompts.load_prompt("discover")
    for kept in ("Это относится и к каждой связи", "Наличие кода не доказывает", "спроси именно о существовании",
                 "**Самопроверка (обязательна).**", "Подтверждение (что там сказано, без секретов)"):
        assert kept in text
    assert "mainSystem.web" not in text   # образец не должен подсказывать, что у проекта есть веб-интерфейс


def test_discover_reads_delivery_first_then_code_then_docs():
    text = prompts.load_prompt("discover")
    order = [text.index(mark) for mark in ("**Скелет — из CI/CD и IaC.**", "**Код — точечно.**",
                                           "**Документация — про людей и назначение.**", "Определи:")]
    assert order == sorted(order)
    assert "Если CI/CD и IaC нет" in text


def test_discover_reads_infrastructure_and_config_files_only_through_read_structure():
    text = prompts.load_prompt("discover")
    for kept in ("читай **только** инструментом `read_structure`", "даже если `scan` ничего в них не нашёл",
                 "не читай `.env*` и файлы, где `scan` нашёл `SECRET`", "Скрытые значения не угадывай"):
        assert kept in text
    assert "`read_structure`" in prompts.host_prompt("discover")


def test_every_file_kind_named_in_the_prompt_is_supported_by_the_tool():
    text = prompts.load_prompt("discover")
    rule = next(line for line in text.splitlines() if "читай **только** инструментом `read_structure`" in line)
    patterns = re.findall("`([^`]*[.*][^`]*)`", rule.split("читай")[0])
    assert len(patterns) >= 6
    for pattern in patterns:
        assert parser_for(pattern.replace("*", "")), pattern


def test_discover_does_not_treat_an_empty_setting_as_a_link():
    text = prompts.load_prompt("discover")
    assert "Название настройки само по себе не доказывает связь" in text and "из списка `empty`" in text


def test_routes_do_not_accept_host_only_commands(tmp_path):
    path = tmp_path / "architect.yaml"
    path.write_text("default_model: m\nroutes:\n  discover:\n    model: x\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="Неизвестная команда"):
        load_config(path)
