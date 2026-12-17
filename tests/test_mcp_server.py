"""MCP-сервер режима хоста `architect mcp` (spec 003, задача B2, ADR 0011/0012).

Сервер запускается отдельным процессом (без litellm — проверка границы) и опрашивается нашим McpSession
как клиентом; удалённый Structurizr подменён фейком, который записывает полученное. Сети и LLM нет.
Общие фикстуры — в conftest.py и mcp_helpers.py.
"""
import pytest

from mcp_helpers import PATH, REAL, MODEL, serve



# ---- набор инструментов ----

def test_exposes_exactly_these_tools_and_no_read_file(env):
    with serve(env) as s:
        assert set(s.tool_names) == {"read_dsl", "read_structure", "scan", "clean_list", "init_status", "validate", "inspect"}


def test_no_remote_flag_hides_validate_and_inspect_and_never_starts_the_remote(env):
    with serve(env, "--no-remote") as s:
        assert set(s.tool_names) == {"read_dsl", "read_structure", "scan", "clean_list", "init_status"}
        s.call("read_dsl", PATH)
    assert env.received() == [] and not env.record.exists()


# ---- read_dsl и песочница ----

def test_read_dsl_returns_the_whole_model_with_includes_expanded(env):
    with serve(env) as s:
        result = s.call("read_dsl", PATH)
    assert not result.is_error and "!include" not in result.text
    assert 'softwareSystem "Zorblax"' in result.text          # хосту — настоящие значения, это его же файлы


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
    assert 'zorblax = softwareSystem "<NAME_1>"' in sent       # идентификатор кода цел (ADR 0006)


def test_answer_is_unmasked_before_it_reaches_the_host(env):
    (env.project / "structurizr" / "domains" / "model.dsl").write_text(
        MODEL + '        broken = person "Zorblax BROKEN"\n', encoding="utf-8")
    with serve(env) as s:
        answer = s.call("validate", PATH).text
    assert 'person "Zorblax BROKEN"' in answer                  # сервис видел «<NAME_1> BROKEN», хост получил настоящее
    assert "<NAME_1>" not in answer
    assert "model.dsl:3" in answer                              # расшифровка строк на месте
    assert "Zorblax" not in env.received()[0]["dsl"]


def test_inspect_goes_through_the_same_masked_path(env):
    with serve(env) as s:
        assert "ERROR: example finding" in s.call("inspect", PATH).text
    (call,) = env.received()
    assert call["tool"] == "inspect" and "Zorblax" not in call["dsl"]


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
    assert "Zorblax" not in env.received()[0]["dsl"]


def test_unavailable_remote_is_a_readable_tool_error_and_the_server_survives(env):
    env.write_config(command="/нет/такой/команды", args=[])
    with serve(env) as s:
        result = s.call("validate", PATH)
        assert result.is_error and "Не удалось подключиться" in result.text
        assert s.call("validate", PATH).is_error                # повторная попытка тоже честная ошибка
        assert not s.call("read_dsl", PATH).is_error            # локальные инструменты работают


def test_masking_failure_sends_nothing(env):
    (env.root / "terms.yaml").write_text("nmaes:\n  - Zorblax\n", encoding="utf-8")    # битый словарь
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


# ---- clean_list ----

def test_clean_list_shows_files_and_removes_nothing(env):
    before = sorted(env.project.rglob("*"))
    with serve(env, "--no-remote") as s:
        result = s.call("clean_list", {})
    assert not result.is_error and "structurizr/domains/model.dsl" in result.text and "Без метки" in result.text
    for value in REAL:
        assert value not in result.text
    assert sorted(env.project.rglob("*")) == before and env.received() == []


def test_clean_list_refusal_is_a_tool_error_and_the_server_survives(env):
    (env.project / "structurizr").rename(env.project / "elsewhere")
    (env.project / "structurizr").symlink_to(env.project / "elsewhere", target_is_directory=True)
    with serve(env) as s:
        result = s.call("clean_list", {})
        assert result.is_error and "ничего не удаляй" in result.text
        assert not s.call("scan", {}).is_error


# ---- init_status ----

def test_init_status_reports_all_steps_and_changes_nothing(env):
    before = sorted(env.project.rglob("*"))
    with serve(env, "--no-remote") as s:
        result = s.call("init_status", {})
    assert not result.is_error
    for key in ("environment", "portability", "guard", "docker", "dictionary"):
        assert f"Шаг «{key}»" in result.text
    for value in REAL:
        assert value not in result.text
    assert sorted(env.project.rglob("*")) == before and env.received() == []


def test_init_status_one_step_and_unknown_step(env):
    with serve(env, "--no-remote") as s:
        one = s.call("init_status", {"step": "dictionary"})
        assert "Шаг «dictionary»" in one.text and "Шаг «guard»" not in one.text
        bad = s.call("init_status", {"step": "nope"})
        assert bad.is_error and "Допустимо" in bad.text
        assert not s.call("scan", {}).is_error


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


# ---- MCP-промпты: команды как слэш-команды хоста (spec 003, B5) ----

def test_commands_are_exposed_as_prompts(env):
    with serve(env) as s:
        names = {p.name for p in s.prompts}
        described = all(p.description for p in s.prompts)
    assert names == {"validate", "analyze", "requirements", "increment", "discover", "clean", "init"} and described


def test_validate_prompt_is_hidden_without_the_remote(env):
    with serve(env, "--no-remote") as s:
        assert {p.name for p in s.prompts} == {"analyze", "requirements", "increment", "discover", "clean", "init"}


def test_text_commands_take_a_text_argument_the_others_take_none(env):
    with serve(env) as s:
        args = {p.name: [a for a, _ in p.arguments] for p in s.prompts}
    assert args == {"validate": [], "analyze": [], "requirements": ["text"], "increment": ["text"], "discover": [], "clean": [], "init": ["step"]}


def test_init_prompt_works_with_and_without_a_step(env):
    with serve(env) as s:
        everything = s.get_prompt("init")
        one = s.get_prompt("init", {"step": "dictionary"})
    assert "Выполни команду." in everything and "Выполни только шаг `dictionary`." in one


def test_prompt_body_is_the_command_prompt_plus_the_users_input(env):
    from architect.core.prompts import load_prompt
    with serve(env) as s:
        validate = s.get_prompt("validate")
        increment = s.get_prompt("increment", {"text": "Добавить модуль отчётов"})
    assert load_prompt("validate").strip() in validate and "Выполни команду" in validate
    assert load_prompt("increment").strip() in increment and "Добавить модуль отчётов" in increment
    assert "read_dsl" in increment and "собственный инструмент чтения файлов" in validate   # пояснение для хоста


def test_empty_text_for_a_text_command_is_an_error_not_an_empty_prompt(env):
    with serve(env) as s:
        with pytest.raises(Exception):
            s.get_prompt("requirements", {"text": "   "})


# ---- лимит вывода read_dsl под лимиты хоста (spec 003, B5) ----

def test_read_dsl_output_is_cut_at_the_configured_limit_with_a_way_out(env):
    with serve(env, "--max-output-chars", "100") as s:
        text = s.call("read_dsl", PATH).text
    assert "[модель обрезана" in text and "--max-output-chars" in text and "MAX_MCP_OUTPUT_TOKENS" in text
    assert len(text) < 700


def test_default_limit_fits_claude_codes_default_output_budget(env):
    from architect.mcp_server.server import DEFAULT_MAX_OUTPUT_CHARS
    assert 20_000 <= DEFAULT_MAX_OUTPUT_CHARS <= 75_000      # 25 000 токенов × 2–3 символа на токен


def test_a_small_model_is_not_cut_by_the_default_limit(env):
    with serve(env) as s:
        assert "обрезана" not in s.call("read_dsl", PATH).text


@pytest.mark.parametrize("value", ["0", "-5", "abc", "50"])
def test_nonsensical_limit_is_a_startup_error(env, value):
    with pytest.raises(Exception):
        with serve(env, "--max-output-chars", value):
            pass


# ---- instructions: Codex гарантированно читает только первые 512 символов ----

def test_server_instructions_fit_into_codexs_guaranteed_512_chars():
    from architect.mcp_server.server import INSTRUCTIONS
    assert len(INSTRUCTIONS) <= 512
