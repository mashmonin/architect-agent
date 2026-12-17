"""Описания инструментов для моделей хоста (spec 003, задача B3): честность — часть контракта."""
import pytest

from architect.core.clean import CLEAN_LIST
from architect.core.init_status import INIT_STATUS
from architect.core.scan import SCAN
from architect.core.structure import make_read_structure
from architect.core.structurizr import TOOLS, structurizr_tools
from architect.core.tools import READ_DSL

from mcp_helpers import serve

DESCRIPTION = {
    "read_dsl": READ_DSL.spec["function"]["description"],
    "scan": SCAN.spec["function"]["description"],
    "clean_list": CLEAN_LIST.spec["function"]["description"],
    "init_status": INIT_STATUS.spec["function"]["description"],
    "read_structure": make_read_structure().spec["function"]["description"],
    **TOOLS,
}


# ---- что обязано быть сказано ----

@pytest.mark.parametrize("name", ["validate", "inspect"])
def test_remote_tools_warn_that_the_model_leaves_the_machine_and_how_it_is_protected(name):
    text = DESCRIPTION[name]
    assert "mcp.structurizr.com" in text            # куда уходит
    assert "заглушк" in text and "masking" in text   # чем защищено и где настраивается


def test_validate_asks_the_model_to_quote_the_answer_and_not_invent_errors():
    text = DESCRIPTION["validate"]
    assert "дословно" in text and "OK" in text and "не додумывай" in text.lower()


def test_inspect_says_it_returns_findings_not_structure_and_points_to_read_dsl():
    text = DESCRIPTION["inspect"]
    assert "НЕ структуру" in text and "read_dsl" in text and "ERROR" in text


def test_read_dsl_says_includes_are_expanded_and_nothing_is_sent_out():
    text = DESCRIPTION["read_dsl"]
    assert "!include" in text and "не отправляет" in text


def test_scan_says_values_are_never_shown_and_clean_is_not_a_guarantee():
    text = DESCRIPTION["scan"]
    assert "не показывает" in text and "не проверялись" in text


@pytest.mark.parametrize("name", list(DESCRIPTION))
def test_every_description_is_substantial_but_not_a_wall_of_text(name):
    assert 80 <= len(DESCRIPTION[name]) <= 900


def test_shared_texts_are_the_ones_registered_in_the_tools():
    registered = {t.name: t.spec["function"]["description"] for t in structurizr_tools(object())}
    assert registered == {"validate": TOOLS["validate"], "inspect": TOOLS["inspect"]}


def test_clean_list_says_it_removes_nothing_and_needs_confirmation():
    text = DESCRIPTION["clean_list"]
    assert "ничего не удаляет" in text and "подтверждения" in text and "без метки" in text


def test_init_status_says_it_only_reads_and_needs_consent_before_changes():
    text = DESCRIPTION["init_status"]
    assert "Только читает" in text and "ничего не меняет" in text and "согласия" in text


# ---- то, что реально видит хост (описания и схемы через протокол) ----

def test_host_sees_the_same_descriptions_and_schemas_through_the_protocol(env):
    with serve(env) as s:
        seen = {t.name: t for t in s.tools}
    assert set(seen) == set(DESCRIPTION)
    for name, tool in seen.items():
        assert tool.description == DESCRIPTION[name], name
        if name == "clean_list":
            assert not tool.input_schema.get("properties")              # путь задать нельзя
            continue
        if name == "init_status":
            assert list(tool.input_schema["properties"]) == ["step"] and "step" not in tool.input_schema.get("required", [])
            continue
        prop = tool.input_schema["properties"]["path"]
        assert prop["type"] == "string" and len(prop["description"]) > 10
    for name in ("read_dsl", "read_structure", "validate", "inspect"):
        assert seen[name].input_schema["required"] == ["path"]
    assert "path" not in seen["scan"].input_schema.get("required", [])     # у scan путь необязателен


def test_server_instructions_mention_all_tools_and_paths_are_relative(env):
    from architect.mcp_server.server import INSTRUCTIONS
    for name in ("read_dsl", "read_structure", "validate", "inspect", "scan", "clean_list"):
        assert name in INSTRUCTIONS
    assert "относительно корня проекта" in INSTRUCTIONS
