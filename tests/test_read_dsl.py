"""Инструмент read_dsl: вся модель одним текстом (spec 001, задача 7г, ADR 0010)."""
import json

import pytest

from architect.core import tools as tools_module
from architect.cli.agent import run_agent
from architect.core.gateway import Masker, Terms
from architect.cli.llm import Function, Reply, ToolCall
from architect.core.structurizr import TOOLS
from architect.core.tools import MAX_FILE_CHARS, default_tools

WORKSPACE = 'workspace "Zorblax" {\n    model {\n        !include "m.dsl"\n    }\n}\n'
MODEL = 'zorblax = softwareSystem "Zorblax" "Почта ivan@zorblax.example"\n'


@pytest.fixture
def project(tmp_path):
    (tmp_path / "workspace.dsl").write_text(WORKSPACE, encoding="utf-8")
    (tmp_path / "m.dsl").write_text(MODEL, encoding="utf-8")
    return tmp_path


def read_dsl(project, path="workspace.dsl", masker=None):
    return default_tools().run(project, "read_dsl", {"path": path}, masker)


def test_returns_whole_model_with_includes_expanded_and_is_marked_dsl(project):
    result = read_dsl(project)
    assert "!include" not in result.text and "softwareSystem" in result.text and result.dsl is True


def test_is_a_local_tool_that_works_without_masker(project):
    assert not default_tools()._tools["read_dsl"].external
    assert "softwareSystem" in read_dsl(project, masker=None).text


@pytest.mark.parametrize("path, message", [
    ("нет.dsl", "не найден"),
    ("../outside.dsl", "вне директории"),
    ("notes.md", "только файлы .dsl"),
])
def test_problems_become_error_text_not_dsl(project, path, message):
    (project / "notes.md").write_text("x", encoding="utf-8")
    result = read_dsl(project, path)
    assert result.text.startswith("Ошибка:") and message in result.text and result.dsl is False


def test_include_escaping_the_project_is_refused(project):
    (project.parent / "secret.dsl").write_text("СЕКРЕТ", encoding="utf-8")
    (project / "workspace.dsl").write_text('!include "../secret.dsl"\n', encoding="utf-8")
    result = read_dsl(project)
    assert "СЕКРЕТ" not in result.text and "вне директории" in result.text


def test_huge_model_is_truncated(project, monkeypatch):
    monkeypatch.setattr(tools_module, "MAX_FILE_CHARS", 50)
    text = read_dsl(project).text
    assert text.startswith("workspace") and "[модель обрезана: показано 50 из " in text   # пометка с цифрами и выходом
    assert text.index("\n... [модель обрезана") == 50    # ровно 50 символов модели, затем пометка


def test_explicit_limit_beats_the_module_default(project):
    from architect.core.tools import make_read_dsl
    text = make_read_dsl(40).run(project, {"path": "workspace.dsl"}, None).text
    assert "показано 40 из" in text


def test_model_reaches_llm_masked_in_dsl_mode(project):
    """Идентификатор кода цел, названия и почта в строках замаскированы (ADR 0006)."""
    seen = []

    def chat(model, messages, **kw):
        seen.append(json.dumps(messages, ensure_ascii=False))
        return replies.pop(0)

    replies = [Reply(None, [ToolCall("c1", Function("read_dsl", json.dumps({"path": "workspace.dsl"})))]), Reply("ок")]
    run_agent("m", [{"role": "user", "content": "Опиши модель"}], project, chat=chat,
              masker=Masker(terms=Terms(names=["Zorblax"])))
    sent = seen[-1]
    assert "Zorblax" not in sent and "ivan@zorblax.example" not in sent
    assert "zorblax = softwareSystem" in sent and "<NAME_1>" in sent and "<EMAIL_1>" in sent


def test_inspect_description_is_honest_about_what_it_returns():
    text = TOOLS["inspect"]
    assert "СПИСОК ЗАМЕЧАНИЙ" in text and "НЕ структуру" in text and "read_dsl" in text
