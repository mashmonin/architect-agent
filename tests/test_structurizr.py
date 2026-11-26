"""Инструменты validate/inspect поверх MCP и секция mcp в конфиге (spec 001, задача 6г)."""
import json

import pytest

from architect.cli.agent import run_agent
from architect.cli.config import load_config
from architect.core.config import ConfigError, McpConfig
from architect.core.gateway import Masker, MaskingError, Terms
from architect.cli.llm import Function, Reply, ToolCall
from architect.core.mcp_client import McpError, McpResult
from architect.core.structurizr import TOOLS, open_tools, structurizr_tools
from architect.core.tools import READ_FILE, ToolSet

WORKSPACE = ('workspace "Zorblax" "Клиника Zorblax" {\n    model {\n        !include "model.dsl"\n    }\n}\n')
MODEL = ('        zorblax = softwareSystem "Zorblax" "Контакт ivan@zorblax.example, сервер 10.0.0.5, password=Sup3rS3cret"\n'
         '        // про Zorblax\n')
REAL = ["Zorblax", "ivan@zorblax.example", "10.0.0.5", "Sup3rS3cret"]


class FakeMcp:
    """Вместо настоящего сервера: запоминает, что ему отправили."""

    def __init__(self, text="OK", is_error=False, error=None):
        self.calls, self.text, self.is_error, self.error = [], text, is_error, error

    def call(self, name, arguments, timeout=None):
        self.calls.append((name, arguments))
        if self.error:
            raise self.error
        return McpResult(self.text, self.is_error)


@pytest.fixture
def project(tmp_path):
    (tmp_path / "workspace.dsl").write_text(WORKSPACE, encoding="utf-8")
    (tmp_path / "model.dsl").write_text(MODEL, encoding="utf-8")
    return tmp_path


def masker():
    return Masker(terms=Terms(names=["Zorblax"]))


def tools_for(mcp):
    return ToolSet(READ_FILE, *structurizr_tools(mcp))


def run(tools, project, name="validate", path="workspace.dsl", m="default"):
    return tools.run(project, name, {"path": path}, masker() if m == "default" else m)


# ---- набор инструментов ----

def test_only_validate_and_inspect_are_exposed_with_path_parameter():
    specs = {t.spec["function"]["name"]: t.spec for t in structurizr_tools(FakeMcp())}
    assert set(specs) == {"validate", "inspect"} == set(TOOLS)
    for spec in specs.values():
        assert spec["function"]["parameters"]["required"] == ["path"]
    assert all(t.external for t in structurizr_tools(FakeMcp()))


# ---- что уходит на MCP ----

def test_includes_are_flattened_and_payload_is_masked(project):
    mcp = FakeMcp()
    run(tools_for(mcp), project)
    (name, args), = mcp.calls
    sent = args["dsl"]
    assert name == "validate" and set(args) == {"dsl"}
    assert "model {\n" in sent and "!include" not in sent       # склеено
    for value in REAL:
        assert value not in sent, f"{value!r} ушло на MCP"
    assert 'zorblax = softwareSystem "<NAME_1>"' in sent         # идентификатор кода цел (ADR 0006)


def test_inspect_uses_the_same_path(project):
    mcp = FakeMcp()
    run(tools_for(mcp), project, name="inspect")
    assert mcp.calls[0][0] == "inspect"


def test_server_answer_is_returned_verbatim_with_line_mapping(project):
    answer = 'The destination element "x" does not exist at line 4: u -> x'
    result = run(tools_for(FakeMcp(answer)), project)
    assert result.text.startswith(answer)                         # ничего не дописано внутрь ответа
    assert "4 → model.dsl:2" in result.text                      # строки склейки: 1-2 workspace, 3-4 model.dsl
    assert result.dsl is False


def test_ok_answer_has_no_annotation(project):
    assert run(tools_for(FakeMcp("OK")), project).text == "OK"


def test_server_error_answer_is_returned_as_is(project):
    result = run(tools_for(FakeMcp("Error invoking method: inspect\nболь", is_error=True)), project, name="inspect")
    assert result.text == "Error invoking method: inspect\nболь"


# ---- ошибки ----

def test_mcp_failure_becomes_error_text(project):
    result = run(tools_for(FakeMcp(error=McpError("MCP-инструмент validate не ответил за 60 с"))), project)
    assert result.text == "Ошибка: MCP-инструмент validate не ответил за 60 с"


def test_dsl_problems_are_error_text_and_nothing_is_sent(project):
    mcp = FakeMcp()
    (project / "workspace.dsl").write_text('!include "../outside.dsl"\n', encoding="utf-8")
    result = run(tools_for(mcp), project)
    assert "вне директории" in result.text and mcp.calls == []


def test_masking_error_stops_everything_and_sends_nothing(project, monkeypatch):
    def boom(self, text, dsl=False):
        raise MaskingError("сломалось")
    monkeypatch.setattr(Masker, "mask", boom)
    mcp = FakeMcp()
    with pytest.raises(MaskingError):
        run(tools_for(mcp), project)
    assert mcp.calls == []


def test_refused_without_masker_and_nothing_sent(project):
    mcp = FakeMcp()
    result = run(tools_for(mcp), project, m=None)
    assert "маскирование не настроено" in result.text and mcp.calls == []


# ---- через агента: ни LLM, ни MCP не видят настоящих значений ----

class Script:
    def __init__(self, *replies):
        self.replies, self.seen = list(replies), []

    def __call__(self, model, messages, **kw):
        self.seen.append(json.dumps(messages, ensure_ascii=False))
        return self.replies.pop(0)


def test_agent_end_to_end_nothing_real_reaches_llm_or_mcp(project):
    mcp = FakeMcp('The destination element "<NAME_1>" does not exist at line 4')
    call = Reply(None, [ToolCall("c1", Function("validate", json.dumps({"path": "workspace.dsl"})))])
    llm = Script(call, Reply("Ошибка в <NAME_1>"))
    answer = run_agent("m", [{"role": "user", "content": "Проверь модель Zorblax"}], project,
                       chat=llm, masker=masker(), tools=tools_for(mcp))
    outside = "\n".join(llm.seen) + json.dumps(mcp.calls, ensure_ascii=False)
    for value in REAL:
        assert value not in outside, f"{value!r} ушло наружу"
    assert answer == "Ошибка в Zorblax"                          # пользователю — настоящие значения


# ---- open_tools ----

def test_open_tools_without_config_gives_only_local_tools():
    with open_tools(None) as tools:
        assert [s["function"]["name"] for s in tools.specs] == ["read_file", "read_dsl"]


def test_open_tools_degrades_gracefully_when_mcp_is_unavailable():
    notes = []
    with open_tools(McpConfig(command="/нет/такой/команды", args=[], timeout=10), notify=notes.append) as tools:
        assert [s["function"]["name"] for s in tools.specs] == ["read_file", "read_dsl"]
    assert len(notes) == 1 and "MCP Structurizr недоступен" in notes[0]


def test_open_tools_with_working_server_adds_validate_and_inspect():
    import sys
    from pathlib import Path
    fake = str(Path(__file__).parent / "fake_mcp_server.py")
    with open_tools(McpConfig(command=sys.executable, args=[fake], timeout=30)) as tools:
        names = [s["function"]["name"] for s in tools.specs]
        assert names == ["read_file", "read_dsl", "validate", "inspect"]


# ---- секция mcp в конфиге ----

def cfg(tmp_path, body):
    p = tmp_path / "architect.yaml"
    p.write_text("default_model: m\n" + body, encoding="utf-8")
    return load_config(p)


def test_mcp_absent_means_disabled(tmp_path):
    assert cfg(tmp_path, "").mcp is None


def test_mcp_defaults_use_npx_with_yes_flag(tmp_path):
    mcp = cfg(tmp_path, "mcp:\n  structurizr: {}\n").mcp
    assert mcp.command == "npx" and mcp.args[0] == "-y" and mcp.timeout == 60


def test_mcp_explicit_values(tmp_path):
    mcp = cfg(tmp_path, "mcp:\n  structurizr:\n    command: node\n    args: [a.js]\n    timeout: 5\n").mcp
    assert (mcp.command, mcp.args, mcp.timeout) == ("node", ["a.js"], 5)


@pytest.mark.parametrize("body", [
    "mcp: yes\n",
    "mcp:\n  other: {}\n",
    "mcp:\n  structurizr:\n    comand: npx\n",
    "mcp:\n  structurizr:\n    command: ''\n",
    "mcp:\n  structurizr:\n    args: npx\n",
    "mcp:\n  structurizr:\n    timeout: 0\n",
    "mcp:\n  structurizr:\n    timeout: true\n",
])
def test_mcp_bad_config_is_error(tmp_path, body):
    with pytest.raises(ConfigError):
        cfg(tmp_path, body)


def test_real_config_enables_structurizr_mcp():
    from architect.core.config import DEFAULT_CONFIG
    mcp = load_config(DEFAULT_CONFIG).mcp
    assert mcp is not None and "mcp-remote" in mcp.args and mcp.args[0] == "-y"


# ---- промпты ----

@pytest.mark.parametrize("command", ["validate", "analyze"])
def test_prompts_use_path_not_dsl_text(command):
    from architect.core.prompts import load_prompt
    text = load_prompt(command)
    assert "параметром `path`" in text and "в параметре `dsl`" not in text
