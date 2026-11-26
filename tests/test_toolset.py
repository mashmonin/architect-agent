"""Реестр инструментов и правило для внешних инструментов (spec 001, задача 6б, ADR 0007)."""
import json

import pytest

from architect.cli.agent import run_agent
from architect.core.gateway import Masker, Terms
from architect.cli.llm import Function, Reply, ToolCall
from architect.core.tools import READ_FILE, Tool, ToolError, ToolResult, ToolSet, default_tools


def spec(name):
    return {"type": "function", "function": {"name": name, "description": "t",
                                             "parameters": {"type": "object", "properties": {}}}}


class Recorder:
    """Инструмент, который запоминает, как его вызвали."""

    def __init__(self, name="ext", external=True, text="ответ"):
        self.calls, self.text = [], text
        self.tool = Tool(spec(name), self._run, external=external)

    def _run(self, project, args, masker):
        self.calls.append((project, args, masker))
        return ToolResult(self.text)


def test_default_set_has_read_file_and_read_dsl():
    assert [s["function"]["name"] for s in default_tools().specs] == ["read_file", "read_dsl"]


def test_specs_list_all_tools():
    tools = ToolSet(READ_FILE, Recorder("validate").tool)
    assert [s["function"]["name"] for s in tools.specs] == ["read_file", "validate"]


def test_duplicate_tool_name_is_rejected():
    with pytest.raises(ValueError):
        ToolSet(READ_FILE, READ_FILE)


def test_unknown_tool_is_error_text(tmp_path):
    assert "неизвестный инструмент" in ToolSet().run(tmp_path, "nope", {}).text


def test_local_tool_runs_without_masker(tmp_path):
    rec = Recorder(external=False)
    assert ToolSet(rec.tool).run(tmp_path, "ext", {}, None).text == "ответ"


def test_external_tool_is_refused_without_masker_and_not_called(tmp_path):
    rec = Recorder(external=True)
    result = ToolSet(rec.tool).run(tmp_path, "ext", {"path": "x"}, masker=None)
    assert "маскирование не настроено" in result.text
    assert rec.calls == []  # до инструмента дело не дошло — наружу ничего не ушло


def test_external_tool_runs_with_masker_and_receives_it(tmp_path):
    rec, masker = Recorder(), Masker()
    ToolSet(rec.tool).run(tmp_path, "ext", {"path": "x"}, masker)
    assert rec.calls == [(tmp_path, {"path": "x"}, masker)]


def test_tool_error_becomes_error_text_not_exception(tmp_path):
    def boom(project, args, masker):
        raise ToolError("не вышло")
    result = ToolSet(Tool(spec("t"), boom)).run(tmp_path, "t", {})
    assert result.text == "Ошибка: не вышло" and result.dsl is False


# ---- через агента ----

class Script:
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def __call__(self, model, messages, **kw):
        self.calls.append((json.loads(json.dumps(messages)), kw.get("tools")))
        return self.replies.pop(0)


def call(name, **args):
    return Reply(None, [ToolCall("c1", Function(name, json.dumps(args)))])


def test_agent_sends_specs_of_all_tools_and_runs_external_one(tmp_path):
    rec = Recorder("validate", text="OK")
    script = Script(call("validate", path="a.dsl"), Reply("готово"))
    answer = run_agent("m", [{"role": "user", "content": "q"}], tmp_path, chat=script,
                       masker=Masker(), tools=ToolSet(READ_FILE, rec.tool))
    assert answer == "готово"
    assert [s["function"]["name"] for s in script.calls[0][1]] == ["read_file", "validate"]
    assert rec.calls[0][1] == {"path": "a.dsl"}
    assert script.calls[1][0][-1]["content"] == "OK"


def test_agent_does_not_run_external_tool_when_masker_is_missing(tmp_path):
    rec = Recorder("validate")
    script = Script(call("validate", path="a.dsl"), Reply("ок"))
    run_agent("m", [{"role": "user", "content": "q"}], tmp_path, chat=script, tools=ToolSet(rec.tool))
    assert rec.calls == []
    assert "маскирование не настроено" in script.calls[1][0][-1]["content"]


def test_agent_unmasks_path_for_external_tool_and_masks_its_result(tmp_path):
    rec = Recorder("validate", text="ошибка в Lavamed/a.dsl")  # ответ внешнего сервиса
    masker = Masker(terms=Terms(names=["Lavamed"]))
    script = Script(call("validate", path="<NAME_1>/a.dsl"), Reply("ок"))
    run_agent("m", [{"role": "user", "content": "папка Lavamed"}], tmp_path, chat=script, masker=masker,
              tools=ToolSet(rec.tool))
    assert rec.calls[0][1] == {"path": "Lavamed/a.dsl"}              # инструмент получил настоящий путь
    assert script.calls[1][0][-1]["content"] == "ошибка в <NAME_1>/a.dsl"  # а модель увидела маскированный ответ


# ---- флаг ошибки и доступ по имени (нужны MCP-серверу, spec 003 B2) ----

def test_error_results_are_flagged_and_successes_are_not(tmp_path):
    ok = ToolSet(Recorder(external=False).tool).run(tmp_path, "ext", {}, None)
    unknown = ToolSet().run(tmp_path, "nope", {})
    assert ok.error is False and unknown.error is True
    refused = ToolSet(Recorder(external=True).tool).run(tmp_path, "ext", {}, masker=None)
    assert refused.error is True


def test_get_and_names(tmp_path):
    rec = Recorder("a", external=False)
    tools = ToolSet(READ_FILE, rec.tool)
    assert tools.names == ["read_file", "a"] and tools.get("a") is rec.tool and tools.get("нет") is None
