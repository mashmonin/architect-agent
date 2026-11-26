"""MCP-сервер режима хоста `architect mcp` (spec 003, задача B2, ADR 0011/0012).

Сервер запускается отдельным процессом (без litellm — проверка границы) и опрашивается нашим McpSession
как клиентом; удалённый Structurizr подменён фейком, который записывает полученное. Сети и LLM нет.
"""
import json
import sys
from contextlib import contextmanager
from pathlib import Path

import pytest
import yaml

from architect.core.mcp_client import McpSession

HERE = Path(__file__).parent
FAKE_REMOTE = str(HERE / "fake_structurizr_server.py")
REAL = ["Lavamed", "ivan@lavamed.ru", "10.0.0.5", "Sup3rS3cret"]
WORKSPACE = 'workspace "Lavamed" "Клиника" {\n    model {\n        !include "domains/model.dsl"\n    }\n}\n'
MODEL = ('        lavamed = softwareSystem "Lavamed" "Почта ivan@lavamed.ru, password=Sup3rS3cret"\n'
         '        // сервер 10.0.0.5\n')


@pytest.fixture
def env(tmp_path):
    project = tmp_path / "proj"
    (project / "structurizr" / "domains").mkdir(parents=True)
    (project / "structurizr" / "workspace.dsl").write_text(WORKSPACE, encoding="utf-8")
    (project / "structurizr" / "domains" / "model.dsl").write_text(MODEL, encoding="utf-8")
    (tmp_path / "terms.yaml").write_text("names:\n  - Lavamed\n", encoding="utf-8")

    class Env:
        pass
    e = Env()
    e.project, e.root = project, tmp_path
    e.record = tmp_path / "received.jsonl"
    e.config = tmp_path / "architect.yaml"

    def write_config(masking=None, command=sys.executable, args=None):
        data = {"masking": masking if masking is not None else {"terms_file": "terms.yaml"},
                "mcp": {"structurizr": {"command": command,
                                        "args": args if args is not None else [FAKE_REMOTE, "--record", str(e.record)],
                                        "timeout": 30}}}
        e.config.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    e.write_config = write_config
    write_config()
    e.received = lambda: ([json.loads(l) for l in e.record.read_text(encoding="utf-8").splitlines()]
                          if e.record.exists() else [])
    return e


@contextmanager
def serve(env, *flags, config=True, project=None):
    """Запустить `architect mcp` отдельным процессом без litellm и подключиться к нему клиентом."""
    argv = ["mcp", "--project", str(project or env.project), *flags]
    if config:
        argv += ["--config", str(env.config)]
    code = ("import sys; sys.modules['litellm'] = None; from architect.main import main; "
            f"sys.exit(main({argv!r}))")
    with McpSession(sys.executable, ["-c", code], timeout=60) as session:
        yield session


PATH = {"path": "structurizr/workspace.dsl"}


# ---- набор инструментов ----

def test_exposes_exactly_the_four_tools_and_no_read_file(env):
    with serve(env) as s:
        assert set(s.tool_names) == {"read_dsl", "scan", "validate", "inspect"}


def test_no_remote_flag_hides_validate_and_inspect_and_never_starts_the_remote(env):
    with serve(env, "--no-remote") as s:
        assert set(s.tool_names) == {"read_dsl", "scan"}
        s.call("read_dsl", PATH)
    assert env.received() == [] and not env.record.exists()


# ---- read_dsl и песочница ----

def test_read_dsl_returns_the_whole_model_with_includes_expanded(env):
    with serve(env) as s:
        result = s.call("read_dsl", PATH)
    assert not result.is_error and "!include" not in result.text
    assert 'softwareSystem "Lavamed"' in result.text          # хосту — настоящие значения, это его же файлы


@pytest.mark.parametrize("path, message", [
    ("structurizr/нет.dsl", "не найден"),
    ("../outside.dsl", "вне директории"),
    ("structurizr/domains", "каталог"),
])
def test_read_dsl_problems_are_tool_errors_with_a_readable_message(env, path, message):
    with serve(env) as s:
        result = s.call("read_dsl", {"path": path})
        assert result.is_error and message in result.text
        assert s.call("read_dsl", PATH).is_error is False         # сервер после ошибки жив


# ---- validate / inspect: маскирование участка к удалённому сервису ----

def test_remote_receives_only_masked_dsl_and_identifiers_stay(env):
    with serve(env) as s:
        assert s.call("validate", PATH).text == "OK"
    (call,) = env.received()
    sent = call["dsl"]
    assert call["tool"] == "validate" and "!include" not in sent
    for value in REAL:
        assert value not in sent, f"{value!r} ушло на удалённый сервис"
    assert 'lavamed = softwareSystem "<NAME_1>"' in sent       # идентификатор кода цел (ADR 0006)


def test_answer_is_unmasked_before_it_reaches_the_host(env):
    (env.project / "structurizr" / "domains" / "model.dsl").write_text(
        MODEL + '        broken = person "Lavamed BROKEN"\n', encoding="utf-8")
    with serve(env) as s:
        answer = s.call("validate", PATH).text
    assert 'person "Lavamed BROKEN"' in answer                  # сервис видел «<NAME_1> BROKEN», хост получил настоящее
    assert "<NAME_1>" not in answer
    assert "model.dsl:3" in answer                              # расшифровка строк на месте
    assert "Lavamed" not in env.received()[0]["dsl"]


def test_inspect_goes_through_the_same_masked_path(env):
    with serve(env) as s:
        assert "ERROR: example finding" in s.call("inspect", PATH).text
    (call,) = env.received()
    assert call["tool"] == "inspect" and "Lavamed" not in call["dsl"]


def test_placeholders_are_consistent_across_calls_in_one_server_process(env):
    with serve(env) as s:
        s.call("validate", PATH)
        s.call("inspect", PATH)
    first, second = env.received()
    assert first["dsl"] == second["dsl"]


def test_remote_is_connected_lazily_on_first_use(env):
    with serve(env) as s:
        s.call("read_dsl", PATH)
        s.call("scan", {})
        assert not env.record.exists()                          # до validate удалённый сервис не запускался
        s.call("validate", PATH)
        assert env.record.exists()


def test_masking_can_be_switched_off_explicitly_in_config(env):
    env.write_config(masking={"categories": [], "terms_file": "terms.yaml"})
    with serve(env) as s:
        s.call("validate", PATH)
    assert "Sup3rS3cret" in env.received()[0]["dsl"]            # осознанный отказ пользователя


def test_project_config_is_used_when_no_config_flag_is_given(env):
    config = env.project / "architect.yaml"
    config.write_text(env.config.read_text(encoding="utf-8").replace("terms.yaml", str(env.root / "terms.yaml")),
                      encoding="utf-8")
    with serve(env, config=False) as s:
        s.call("validate", PATH)
    assert "Lavamed" not in env.received()[0]["dsl"]


def test_unavailable_remote_is_a_readable_tool_error_and_the_server_survives(env):
    env.write_config(command="/нет/такой/команды", args=[])
    with serve(env) as s:
        result = s.call("validate", PATH)
        assert result.is_error and "Не удалось подключиться" in result.text
        assert s.call("validate", PATH).is_error                # повторная попытка тоже честная ошибка
        assert not s.call("read_dsl", PATH).is_error            # локальные инструменты работают


def test_masking_failure_sends_nothing(env):
    (env.root / "terms.yaml").write_text("nmaes:\n  - Lavamed\n", encoding="utf-8")    # битый словарь
    with pytest.raises(Exception):
        with serve(env) as s:                                    # сервер не стартует с неработающей защитой
            s.call("validate", PATH)
    assert env.received() == []


# ---- scan ----

def test_scan_reports_places_not_values(env):
    with serve(env) as s:
        text = s.call("scan", {"path": "structurizr"}).text
    assert "SECRET" in text and "model.dsl" in text
    for value in REAL:
        assert value not in text, f"{value!r} в отчёте scan"


def test_scan_path_defaults_to_the_project_and_is_sandboxed(env):
    with serve(env) as s:
        assert "Просмотрено файлов" in s.call("scan", {}).text
        outside = s.call("scan", {"path": ".."})
        assert outside.is_error and "вне директории" in outside.text


# ---- запуск ----

def test_missing_project_is_a_clear_startup_error(env, tmp_path):
    with pytest.raises(Exception):
        with serve(env, project=tmp_path / "нет"):
            pass


# ---- ошибка маскирования во время вызова: сервер жив, наружу ничего не ушло (внутрипроцессный тест) ----

def test_masking_error_during_a_call_is_a_tool_error_and_nothing_is_sent(env, monkeypatch):
    import anyio
    from mcp.server.mcpserver.exceptions import ToolError

    from architect.core.config import CoreConfig
    from architect.core.gateway import Masker, MaskingError
    from architect.mcp_server import server as server_module

    class Remote:
        def __init__(self, config):
            self.calls = []

        def call(self, name, arguments, timeout=None):
            self.calls.append(name)

    class Broken(Masker):
        def mask(self, text, dsl=False):
            raise MaskingError("не удалось замаскировать текст; отправка отменена")

    created = []
    monkeypatch.setattr(server_module, "LazyRemote", lambda config: created.append(Remote(config)) or created[-1])
    server, remote = server_module.build_server(env.project, CoreConfig(), Broken())

    async def call():
        return await server.call_tool("validate", PATH)

    with pytest.raises(ToolError, match="отправка отменена"):
        anyio.run(call)
    assert created[0].calls == []                       # удалённый сервис не вызывался
