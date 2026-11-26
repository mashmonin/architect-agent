"""Достоверность validate: дословный ответ MCP и сверка вердикта (spec 001, задача 7в, ADR 0009)."""
import json

import pytest

from architect.cli import app as cli
from architect.cli import llm
from architect.cli.agent import run_agent
from architect.core.prompts import load_prompt
from architect.cli.llm import Function, Reply, ToolCall
from architect.core.mcp_client import McpResult
from architect.core.structurizr import structurizr_tools
from architect.core.tools import ToolSet

OK_VERDICT = "Результат валидации: ✅  - ошибок не найдено"
ERR_VERDICT = "Результат валидации: ❌  - ошибки найдены"
MCP_ERROR = 'The destination element "x" does not exist at line 3: a -> x'


class FakeMcp:
    """Отвечает по очереди: text — строка (всегда одно и то же) или список ответов на вызовы по порядку."""

    def __init__(self, text):
        self.texts, self.calls = ([text] if isinstance(text, str) else list(text)), []

    def call(self, name, arguments, timeout=None):
        self.calls.append(name)
        return McpResult(self.texts[min(len(self.calls), len(self.texts)) - 1], False)


class Script:
    def __init__(self, *replies):
        self.replies = list(replies)

    def __call__(self, model, messages, **kw):
        return self.replies.pop(0)


def call_validate():
    return Reply(None, [ToolCall("c1", Function("validate", json.dumps({"path": "structurizr/workspace.dsl"})))])


@pytest.fixture
def env(tmp_path, monkeypatch):
    project = tmp_path / "proj"
    (project / "structurizr").mkdir(parents=True)
    (project / "structurizr" / "workspace.dsl").write_text('workspace "W" {\n}\n', encoding="utf-8")
    config = tmp_path / "architect.yaml"
    config.write_text("default_model: gigachat-proxy/M\n" + "models:\n  \"gigachat-proxy/*\":\n    api_base: http://localhost:8081/api/v1\n", encoding="utf-8")

    class Env:
        pass
    e = Env()
    e.project, e.config, e.mcp = project, config, None

    def use(mcp_text, *replies):
        e.mcp = FakeMcp(mcp_text)
        monkeypatch.setattr(llm, "chat", Script(*replies))
        from contextlib import contextmanager

        @contextmanager
        def fake_open_tools(cfg, notify=None):
            from architect.core.tools import READ_FILE
            yield ToolSet(READ_FILE, *structurizr_tools(e.mcp))
        monkeypatch.setattr(cli, "open_tools", fake_open_tools)
    e.use = use
    e.run = lambda capsys: (cli.main(["validate", "--project", str(project), "--config", str(config)]), *map(
        lambda o: o, (lambda c: (c.out, c.err))(capsys.readouterr())))
    return e


def test_markers_match_the_real_prompt_format():
    text = load_prompt("validate")          # если формат вывода в промпте изменят — маркеры нужно обновить
    assert "ошибок не найдено" in text and "ошибки найдены" in text


def test_consistent_ok_prints_verbatim_block_without_warning(env, capsys):
    env.use("OK", call_validate(), Reply(OK_VERDICT))
    code, out, err = env.run(capsys)
    assert code == 0 and OK_VERDICT in out
    assert out.rstrip().endswith("--- Ответ MCP (дословно) ---\nOK")
    assert "расходится" not in err and "не вызывала" not in err


def test_model_hallucinating_errors_when_mcp_said_ok_is_flagged(env, capsys):
    env.use("OK", call_validate(), Reply(ERR_VERDICT + "\nThe 'model' element is missing."))   # то самое живое расхождение
    code, out, err = env.run(capsys)
    assert "сервер вернул OK, а модель пишет об ошибках" in err
    assert out.rstrip().endswith("--- Ответ MCP (дословно) ---\nOK")      # правда видна независимо от модели


def test_model_hiding_real_errors_is_flagged(env, capsys):
    env.use(MCP_ERROR, call_validate(), Reply(OK_VERDICT))
    code, out, err = env.run(capsys)
    assert "сервер нашёл ошибки, а модель пишет, что их нет" in err and MCP_ERROR in out


def test_real_errors_reported_honestly_have_no_warning_and_show_verbatim_text(env, capsys):
    env.use(MCP_ERROR, call_validate(), Reply(ERR_VERDICT))
    code, out, err = env.run(capsys)
    assert "расходится" not in err
    assert "--- Ответ MCP (дословно) ---" in out and MCP_ERROR in out.split("--- Ответ MCP (дословно) ---")[1]


def test_validate_never_called_is_flagged(env, capsys):
    env.use("OK", Reply(OK_VERDICT))           # модель сразу «выдала вердикт», не вызвав инструмент
    code, out, err = env.run(capsys)
    assert "не вызывала validate" in err and "--- Ответ MCP" not in out and env.mcp.calls == []


def test_last_validate_call_wins(env, capsys):
    env.use([MCP_ERROR, "OK"], call_validate(), call_validate(), Reply(OK_VERDICT))  # после правки модель проверила снова
    code, out, err = env.run(capsys)
    assert env.mcp.calls == ["validate", "validate"]
    assert out.rstrip().endswith("--- Ответ MCP (дословно) ---\nOK") and "расходится" not in err


def test_other_commands_get_no_mcp_block(env, capsys, monkeypatch):
    env.use("OK", Reply("Сводка"))
    code = cli.main(["analyze", "--project", str(env.project), "--config", str(env.config)])
    out = capsys.readouterr().out
    assert code == 0 and "Ответ MCP" not in out


def test_on_tool_hook_receives_real_unmasked_values(tmp_path):
    (tmp_path / "a.md").write_text("почта ivan@x.ru", encoding="utf-8")
    from architect.core.gateway import Masker
    seen = []
    read = Reply(None, [ToolCall("c1", Function("read_file", json.dumps({"path": "a.md"})))])
    run_agent("m", [{"role": "user", "content": "q"}], tmp_path, chat=Script(read, Reply("ок")), masker=Masker(),
              on_tool=lambda name, args, result: seen.append((name, args, result.text)))
    assert seen == [("read_file", {"path": "a.md"}, "почта ivan@x.ru")]   # журнал локальный: значения настоящие
