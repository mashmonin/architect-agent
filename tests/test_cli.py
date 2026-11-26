"""CLI на фейковой LLM (spec 001, задача 7б, ADR 0008) — без сети."""
import io
import json

import pytest

from architect.cli import app as cli
from architect.cli import llm
from architect.cli.llm import Function, LLMError, Reply, ToolCall

DSL = 'zorblax = softwareSystem "Zorblax" "Контакт ivan@zorblax.example"\n'


class FakeChat:
    """Подмена llm.chat: отвечает по сценарию и запоминает вызовы."""

    def __init__(self, *replies, fail=None):
        self.replies, self.calls, self.fail = list(replies), [], fail

    def __call__(self, model, messages, **kw):
        self.calls.append({"model": model, "messages": json.loads(json.dumps(messages)), "tools": kw.get("tools")})
        if self.fail:
            raise self.fail
        return self.replies.pop(0)


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Проект, конфиг без MCP и со словарём, фейковая LLM."""
    project = tmp_path / "proj"
    (project / "structurizr").mkdir(parents=True)
    (project / "structurizr" / "workspace.dsl").write_text(DSL, encoding="utf-8")
    (tmp_path / "terms.yaml").write_text("names:\n  - Zorblax\n", encoding="utf-8")
    config = tmp_path / "architect.yaml"
    config.write_text("default_model: gigachat-proxy/Default\nmodels:\n  \"gigachat-proxy/*\":\n    api_base: http://localhost:8081/api/v1\n"
                      "masking:\n  terms_file: terms.yaml\n"
                      "routes:\n  validate:\n    model: gigachat-proxy/Fast\n    fallback: [gigachat-proxy/Backup]\n",
                      encoding="utf-8")
    fake = FakeChat(Reply("готово"))
    monkeypatch.setattr(llm, "chat", fake)

    class Env:
        pass
    e = Env()
    e.project, e.config, e.fake = project, config, fake
    e.args = lambda *a: [*a, "--project", str(project), "--config", str(config)]
    return e


def run(env, capsys, *argv):
    code = cli.main(env.args(*argv))
    out = capsys.readouterr()
    return code, out.out, out.err


# ---- команды ----

@pytest.mark.parametrize("command", ["validate", "analyze"])
def test_commands_without_text_use_prompt_as_system_message(env, capsys, command):
    code, out, err = run(env, capsys, command)
    assert code == 0 and out.strip() == "готово"
    messages = env.fake.calls[0]["messages"]
    assert [m["role"] for m in messages] == ["system", "user"]
    assert messages[1]["content"] == "Выполни команду."
    assert "Structurizr" in messages[0]["content"]


@pytest.mark.parametrize("command", ["validate", "analyze", "requirements", "increment"])
def test_each_command_gets_exactly_its_own_prompt(env, capsys, command):
    from architect.core.prompts import load_prompt
    args = [command, "текст"] if command in ("requirements", "increment") else [command]
    run(env, capsys, *args)
    assert env.fake.calls[0]["messages"][0]["content"] == load_prompt(command)


@pytest.mark.parametrize("command", ["requirements", "increment"])
def test_text_commands_pass_user_text(env, capsys, command):
    code, out, _ = run(env, capsys, command, "Нужен модуль отчётов")
    assert code == 0
    assert env.fake.calls[0]["messages"][1]["content"] == "Нужен модуль отчётов"


def test_text_from_stdin(env, capsys, monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO("Потребность из stdin\n"))
    run(env, capsys, "requirements", "-")
    assert env.fake.calls[0]["messages"][1]["content"].strip() == "Потребность из stdin"


def test_empty_text_is_usage_error(env, capsys):
    code, out, err = run(env, capsys, "requirements", "   ")
    assert code == 1 and "Пустой текст потребности" in err and env.fake.calls == []


def test_unknown_command_is_argparse_error(env, capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["deploy"])
    assert e.value.code == 2


def test_answer_goes_to_stdout_and_service_info_to_stderr(env, capsys):
    code, out, err = run(env, capsys, "analyze")
    assert out == "готово\n" and "[модель: gigachat-proxy/Default]" in err


# ---- модель и роутер ----

def test_route_from_config_is_used(env, capsys):
    run(env, capsys, "validate")
    assert env.fake.calls[0]["model"] == "gigachat-proxy/Fast"


def test_model_flag_overrides_route_without_fallback(env, capsys):
    run(env, capsys, "validate", "--model", "ollama/llama3")
    assert env.fake.calls[0]["model"] == "ollama/llama3"


def test_fallback_is_used_and_user_is_told(env, capsys, monkeypatch):
    calls = []

    def flaky(model, messages, **kw):
        calls.append(model)
        if model.endswith("Fast"):
            raise LLMError("лежит")
        return Reply("ответ запасной")
    monkeypatch.setattr(llm, "chat", flaky)
    code, out, err = run(env, capsys, "validate")
    assert code == 0 and out.strip() == "ответ запасной"
    assert calls == ["gigachat-proxy/Fast", "gigachat-proxy/Backup"]
    assert "переключаюсь на gigachat-proxy/Backup" in err and "[модель: gigachat-proxy/Backup]" in err


# ---- ошибки без трассировки ----

def test_all_models_down_is_one_line_error_exit_1(env, capsys, monkeypatch):
    monkeypatch.setattr(llm, "chat", FakeChat(fail=LLMError("сеть")))
    code, out, err = run(env, capsys, "analyze")
    assert code == 1 and out == "" and err.startswith("⚠️") is False and "Ошибка:" in err and "Traceback" not in err


def test_missing_project_is_clear_error(env, capsys):
    code = cli.main(["analyze", "--project", str(env.project / "нет"), "--config", str(env.config)])
    assert code == 1 and "Проект не найден" in capsys.readouterr().err


def test_missing_config_is_clear_error(env, capsys):
    code = cli.main(["analyze", "--project", str(env.project), "--config", str(env.project / "нет.yaml")])
    err = capsys.readouterr().err
    assert code == 1 and "Конфиг не найден" in err and "Traceback" not in err


def test_broken_dictionary_stops_before_any_request(env, capsys):
    (env.config.parent / "terms.yaml").write_text("nmaes: [Zorblax]\n", encoding="utf-8")
    code, out, err = run(env, capsys, "analyze")
    assert code == 1 and "Ошибка:" in err and env.fake.calls == []


def test_keyboard_interrupt_is_exit_130(env, capsys, monkeypatch):
    def interrupted(*a, **k):
        raise KeyboardInterrupt
    monkeypatch.setattr(cli, "run", interrupted)
    assert cli.main(env.args("analyze")) == 130 and "Прервано" in capsys.readouterr().err


# ---- маскирование и песочница ----

def test_nothing_real_reaches_the_llm_and_answer_is_restored(env, capsys, monkeypatch):
    read = Reply(None, [ToolCall("c1", Function("read_file", json.dumps({"path": "structurizr/workspace.dsl"})))])
    fake = FakeChat(read, Reply("Система <NAME_1>, почта <EMAIL_1>"))
    monkeypatch.setattr(llm, "chat", fake)
    code, out, err = run(env, capsys, "analyze")
    sent = json.dumps(fake.calls, ensure_ascii=False)
    assert code == 0 and "<NAME_1>" in sent and "<EMAIL_1>" in sent      # модель видела заглушки
    assert "Zorblax" not in sent and "ivan@zorblax.example" not in sent       # идентификатор кода zorblax — в нижнем регистре
    assert out.strip() == "Система Zorblax, почта ivan@zorblax.example"


def test_agent_cannot_read_outside_project(env, capsys, monkeypatch):
    (env.project.parent / "secret.txt").write_text("СЕКРЕТ", encoding="utf-8")
    read = Reply(None, [ToolCall("c1", Function("read_file", json.dumps({"path": "../secret.txt"})))])
    fake = FakeChat(read, Reply("не вышло"))
    monkeypatch.setattr(llm, "chat", fake)
    run(env, capsys, "analyze")
    assert "СЕКРЕТ" not in json.dumps(fake.calls, ensure_ascii=False)


def test_masking_warning_when_dictionary_is_missing(env, capsys):
    (env.config.parent / "terms.yaml").unlink()
    code, out, err = run(env, capsys, "analyze")
    assert code == 0 and "Словарь названий пуст или не найден" in err


def test_without_mcp_section_only_local_tools_are_offered(env, capsys):
    run(env, capsys, "validate")
    assert [t["function"]["name"] for t in env.fake.calls[0]["tools"]] == ["read_file", "read_dsl"]


def test_python_dash_m_entry_point_exists():
    import importlib.util
    assert importlib.util.find_spec("architect.__main__") is not None


# ---- настройки модели доходят до вызова через CLI (spec 003, C1, ADR 0013) ----

def test_model_settings_from_config_reach_the_call(env, capsys, monkeypatch):
    seen = []

    def spy(model, messages, **kw):
        seen.append(kw)
        return Reply("ок")
    monkeypatch.setattr(llm, "chat", spy)
    run(env, capsys, "analyze")
    assert seen[0]["api_base"] == "http://localhost:8081/api/v1"


def test_dotenv_next_to_the_config_supplies_the_key_and_it_is_never_printed(env, capsys, monkeypatch):
    monkeypatch.setenv("TEST_OR_KEY", "x")
    monkeypatch.delenv("TEST_OR_KEY")                      # после теста переменная не останется в окружении
    env.config.write_text('default_model: openrouter/some-model\nmodels:\n  "openrouter/*":\n    api_key_env: TEST_OR_KEY\n',
                          encoding="utf-8")
    (env.config.parent / ".env").write_text("TEST_OR_KEY=Sup3rS3cretKeyValue123\n", encoding="utf-8")
    seen = []

    def spy(model, messages, **kw):
        seen.append(kw)
        return Reply("ок")
    monkeypatch.setattr(llm, "chat", spy)
    code, out, err = run(env, capsys, "analyze")
    assert code == 0 and seen[0]["api_key"] == "Sup3rS3cretKeyValue123"
    assert "Sup3rS3cretKeyValue123" not in out + err


def test_missing_key_variable_is_a_one_line_error_naming_it(env, capsys, monkeypatch):
    monkeypatch.delenv("TEST_MISSING_KEY", raising=False)
    env.config.write_text('default_model: openrouter/some-model\nmodels:\n  "openrouter/*":\n    api_key_env: TEST_MISSING_KEY\n',
                          encoding="utf-8")
    code, out, err = run(env, capsys, "analyze")
    assert code == 1 and "TEST_MISSING_KEY" in err and "Traceback" not in err and "Ошибка:" in err
