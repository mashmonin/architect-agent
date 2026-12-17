"""Состояние шагов первичной настройки (spec 012): шаги считает код, а не модель."""
import pytest

from architect.core.config import ConfigError
from architect.core.init_status import NA, OK, PROBLEM, collect, format_status

PY = (3, 12, 1)


def found(name):
    return f"/opt/bin/{name}"


def missing(*names):
    return lambda name: None if name in names else found(name)


def step(project, key, which=found, environ=None, python=PY):
    return collect(project, key, which=which, environ={} if environ is None else environ, python=python)[0]


# ---- шаг 1: окружение ----

def test_environment_ok_shows_full_paths_python_and_config_source(tmp_path):
    result = step(tmp_path, "environment")
    assert result.status == OK
    facts = "\n".join(result.facts)
    assert "uv → /opt/bin/uv" in facts and "git → /opt/bin/git" in facts and "npx → /opt/bin/npx" in facts
    assert "Python 3.12.1" in facts and "встроенный" in facts


def test_environment_reports_the_project_config_and_the_local_layer(tmp_path):
    (tmp_path / "architect.yaml").write_text("masking:\n  categories: [secrets]\n", encoding="utf-8")
    (tmp_path / "architect.local.yaml").write_text("mcp:\n  structurizr:\n    command: npx\n", encoding="utf-8")
    facts = "\n".join(step(tmp_path, "environment").facts)
    assert "architect.yaml проекта + architect.local.yaml" in facts


@pytest.mark.parametrize("name", ["uv", "git", "npx"])
def test_missing_tool_is_a_problem_that_names_it_and_points_to_the_local_file(tmp_path, name):
    result = step(tmp_path, "environment", which=missing(name))
    assert result.status == PROBLEM and f"{name}: не найден" in "\n".join(result.facts)
    assert name in result.action and "architect.local.yaml" in result.action


def test_old_python_is_a_problem(tmp_path):
    result = step(tmp_path, "environment", python=(3, 9, 18))
    assert result.status == PROBLEM and "Python 3.9.18" in result.action


def test_broken_config_is_a_problem_not_a_crash(tmp_path):
    (tmp_path / "architect.yaml").write_text("masking: [oops\n", encoding="utf-8")
    result = step(tmp_path, "environment")
    assert result.status == PROBLEM and "разобрать" in result.action


def test_architect_config_variable_selects_the_file(tmp_path):
    other = tmp_path / "other.yaml"
    other.write_text("", encoding="utf-8")
    facts = "\n".join(step(tmp_path, "environment", environ={"ARCHITECT_CONFIG": str(other)}).facts)
    assert "ARCHITECT_CONFIG" in facts


# ---- шаг 2: переносимость ----

def test_portability_clean_project_is_ok(tmp_path):
    assert step(tmp_path, "portability").status == OK


def test_portability_portable_config_is_ok(tmp_path):
    (tmp_path / "architect.yaml").write_text("mcp:\n  structurizr:\n    command: npx\n", encoding="utf-8")
    assert step(tmp_path, "portability").status == OK


def test_portability_machine_path_is_a_problem_with_key_value_and_target_file(tmp_path):
    (tmp_path / "architect.yaml").write_text("mcp:\n  structurizr:\n    command: /Users/ivan/bin/npx\n", encoding="utf-8")
    result = step(tmp_path, "portability")
    assert result.status == PROBLEM
    assert "mcp.structurizr.command: /Users/ivan/bin/npx" in result.command
    assert "architect.local.yaml" in result.action


def test_portability_local_file_must_be_ignored_by_git(tmp_path):
    (tmp_path / "architect.local.yaml").write_text("mcp:\n  structurizr:\n    command: /opt/npx\n", encoding="utf-8")
    result = step(tmp_path, "portability")
    assert result.status == PROBLEM and ".gitignore" in result.action
    (tmp_path / ".gitignore").write_text("*.pyc\narchitect.local.yaml\n", encoding="utf-8")
    assert step(tmp_path, "portability").status == OK


def test_portability_broken_config_is_a_problem(tmp_path):
    (tmp_path / "architect.yaml").write_text("- список\n", encoding="utf-8")
    assert step(tmp_path, "portability").status == PROBLEM


# ---- общее ----

def test_same_files_give_the_same_answer(tmp_path):
    (tmp_path / "architect.yaml").write_text("mcp:\n  structurizr:\n    command: /opt/npx\n", encoding="utf-8")
    assert format_status(collect(tmp_path, which=found, environ={}, python=PY)) == \
           format_status(collect(tmp_path, which=found, environ={}, python=PY))


def test_unknown_step_lists_the_valid_ones(tmp_path):
    with pytest.raises(ConfigError, match="environment"):
        collect(tmp_path, "nope")


def test_status_does_not_change_files(tmp_path):
    (tmp_path / "architect.yaml").write_text("mcp:\n  structurizr:\n    command: /opt/npx\n", encoding="utf-8")
    before = sorted(p.name for p in tmp_path.iterdir())
    collect(tmp_path, which=found, environ={}, python=PY)
    assert sorted(p.name for p in tmp_path.iterdir()) == before


# ---- шаг 3: хук-сторож ----

import json  # noqa: E402

from architect.core.init_status import TODO  # noqa: E402

GUARD_LOCAL = {"hooks": {"PreToolUse": [{"matcher": "Read", "hooks": [
    {"type": "command", "command": "uv", "args": ["run", "--project", "/opt/clone", "architect", "guard"]}]}]}}
GUARD_PATH = {"hooks": {"PreToolUse": [{"matcher": "Read", "hooks": [
    {"type": "command", "command": "architect", "args": ["guard"]}]}]}}


def put(project, name, data):
    path = project / ".claude" / name
    path.parent.mkdir(exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def test_guard_missing_is_todo_and_installed_command_goes_to_the_shared_file_without_paths(tmp_path):
    result = step(tmp_path, "guard")
    assert result.status == TODO and ".claude/settings.json" in result.action
    hook = json.loads(result.command)["hooks"]["PreToolUse"][0]["hooks"][0]
    assert hook["command"] == "architect" and hook["args"] == ["guard"]  # без абсолютных путей


def test_guard_without_installed_command_goes_to_the_local_file_with_the_clone_path(tmp_path):
    result = step(tmp_path, "guard", which=missing("architect"))
    assert result.status == TODO and ".claude/settings.local.json" in result.action
    args = json.loads(result.command)["hooks"]["PreToolUse"][0]["hooks"][0]["args"]
    assert args[:2] == ["run", "--project"] and args[-2:] == ["architect", "guard"]


def test_guard_existing_target_file_is_to_be_merged_not_overwritten(tmp_path):
    put(tmp_path, "settings.json", {"permissions": {}})
    assert "объедините" in "\n".join(step(tmp_path, "guard").facts)


@pytest.mark.parametrize("name, data", [("settings.json", GUARD_PATH), ("settings.local.json", GUARD_LOCAL)])
def test_guard_present_is_ok(tmp_path, name, data):
    put(tmp_path, name, data)
    assert step(tmp_path, "guard").status == OK


def test_guard_with_machine_path_in_the_shared_file_is_a_problem(tmp_path):
    put(tmp_path, "settings.json", GUARD_LOCAL)
    result = step(tmp_path, "guard")
    assert result.status == PROBLEM and "settings.local.json" in result.action


def test_guard_other_hooks_do_not_count(tmp_path):
    put(tmp_path, "settings.json", {"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [
        {"type": "command", "command": "echo", "args": ["guard"]}]}]}})
    assert step(tmp_path, "guard").status == TODO


def test_guard_broken_settings_is_a_problem_and_is_not_touched(tmp_path):
    put(tmp_path, "settings.json", "{oops")
    result = step(tmp_path, "guard")
    assert result.status == PROBLEM and (tmp_path / ".claude/settings.json").read_text() == "{oops"


def test_guard_no_way_to_run_it_is_a_problem(tmp_path, monkeypatch):
    monkeypatch.setattr("architect.core.init_status.find_clone", lambda: None)
    assert step(tmp_path, "guard", which=missing("architect")).status == PROBLEM


def test_guard_command_written_as_one_string_is_recognised(tmp_path):
    put(tmp_path, "settings.json", {"hooks": {"PreToolUse": [{"matcher": "Read", "hooks": [
        {"type": "command", "command": "architect guard"}]}]}})
    assert step(tmp_path, "guard").status == OK


# ---- шаг 5: просмотрщик (docker) ----

import subprocess  # noqa: E402


class FakeRun:
    def __init__(self, code=0, error=None):
        self.code, self.error, self.calls = code, error, []

    def __call__(self, command, **kw):
        self.calls.append(command)
        if self.error:
            raise self.error
        return subprocess.CompletedProcess(command, self.code, stdout="Docker Compose version v2", stderr="")


@pytest.fixture
def viewer(tmp_path, monkeypatch):
    """Подмена клона: examples/viewer лежит во временной папке."""
    clone = tmp_path / "clone"
    (clone / "examples" / "viewer").mkdir(parents=True)
    monkeypatch.setattr("architect.core.init_status.find_clone", lambda: clone)
    return clone / "examples" / "viewer"


def docker_step(project, run=None, which=found):
    return collect(project, "docker", which=which, environ={}, python=PY, run=run or FakeRun())[0]


@pytest.fixture
def proj(tmp_path):
    folder = tmp_path / "my project"
    (folder / "structurizr").mkdir(parents=True)
    return folder


def test_docker_missing_is_skipped_not_an_error_and_names_the_way_back(proj):
    result = docker_step(proj, which=missing("docker"))
    assert result.status == NA and "init docker" in result.action


def test_docker_missing_never_runs_anything(proj):
    run = FakeRun()
    docker_step(proj, run=run, which=missing("docker"))
    assert run.calls == []


@pytest.mark.parametrize("run", [FakeRun(code=1), FakeRun(error=OSError("нет")),
                                 FakeRun(error=subprocess.TimeoutExpired("docker", 15))])
def test_docker_without_compose_is_skipped(proj, run):
    assert docker_step(proj, run=run).status == NA


def test_docker_only_asks_for_the_compose_version_never_starts_a_container(proj, viewer):
    run = FakeRun()
    docker_step(proj, run=run)
    assert run.calls == [["/opt/bin/docker", "compose", "version"]]


def test_docker_without_a_model_asks_to_discover_first(tmp_path, viewer):
    assert "discover" in docker_step(tmp_path).action


def test_docker_project_not_connected_gives_the_override_and_a_free_number(proj, viewer):
    result = docker_step(proj)
    assert result.status == TODO and "docker-compose.override.yml" in result.action
    assert f"{proj.resolve() / 'structurizr'}:/usr/local/structurizr/2-my-project" in result.command
    assert "services:" in result.command  # файла нет: создаётся целиком


def test_docker_existing_override_gets_one_line_with_the_next_number(proj, viewer):
    (viewer / "docker-compose.override.yml").write_text(
        "services:\n  structurizr:\n    volumes:\n      - /x/structurizr:/usr/local/structurizr/2-a\n"
        "      - /y/structurizr:/usr/local/structurizr/5-b\n", encoding="utf-8")
    result = docker_step(proj)
    assert "usr/local/structurizr/6-my-project" in result.command and "services:" not in result.command


def test_docker_connected_project_is_ok(proj, viewer):
    (viewer / "docker-compose.override.yml").write_text(
        f"services:\n  structurizr:\n    volumes:\n      - {proj.resolve() / 'structurizr'}:/usr/local/structurizr/2-a\n",
        encoding="utf-8")
    assert docker_step(proj).status == OK


# ---- шаг 6: словарь маскирования ----

def dict_step(project, environ=None):
    return collect(project, "dictionary", which=found, environ=environ or {}, python=PY)[0]


def test_dictionary_missing_is_todo_with_a_template_and_says_names_are_not_masked(tmp_path):
    result = dict_step(tmp_path)
    assert result.status == TODO and "маскироваться не будут" in "\n".join(result.facts)
    assert "names: []" in result.command and "не придумываю" in result.action


def test_dictionary_template_is_itself_a_valid_empty_dictionary(tmp_path):
    from architect.core.gateway import load_terms
    from architect.core.init_status import DICTIONARY_TEMPLATE
    (tmp_path / "masking.local.yaml").write_text(DICTIONARY_TEMPLATE, encoding="utf-8")
    assert load_terms(tmp_path / "masking.local.yaml").is_empty


def test_dictionary_empty_file_is_todo(tmp_path):
    (tmp_path / "masking.local.yaml").write_text("names: []\npeople: []\n", encoding="utf-8")
    (tmp_path / ".gitignore").write_text("masking.local.yaml\n", encoding="utf-8")
    assert dict_step(tmp_path).status == TODO


def test_dictionary_filled_and_ignored_is_ok_and_shows_counts_not_words(tmp_path):
    (tmp_path / "masking.local.yaml").write_text("names:\n  - СекретнаяКомпания\npeople: []\n", encoding="utf-8")
    (tmp_path / ".gitignore").write_text("masking.local.yaml\n", encoding="utf-8")
    result = dict_step(tmp_path)
    assert result.status == OK and "names=1" in "\n".join(result.facts)
    assert "СекретнаяКомпания" not in format_status([result])


def test_dictionary_not_in_gitignore_is_a_problem(tmp_path):
    (tmp_path / "masking.local.yaml").write_text("names:\n  - СекретнаяКомпания\n", encoding="utf-8")
    result = dict_step(tmp_path)
    assert result.status == PROBLEM and ".gitignore" in result.action


def test_dictionary_broken_file_is_a_problem_without_the_words(tmp_path):
    (tmp_path / "masking.local.yaml").write_text("names:\n  - ЯЯ\n", encoding="utf-8")
    result = dict_step(tmp_path)
    assert result.status == PROBLEM and "ЯЯ" not in format_status([result])


def test_dictionary_is_not_needed_when_names_are_not_masked(tmp_path):
    (tmp_path / "architect.yaml").write_text("masking:\n  categories: [secrets]\n", encoding="utf-8")
    assert dict_step(tmp_path).status == NA


def test_all_steps_are_reported_in_order_and_dont_touch_files(tmp_path):
    before = sorted(p.name for p in tmp_path.iterdir())
    steps = collect(tmp_path, which=found, environ={}, python=PY, run=FakeRun())
    assert [s.key for s in steps] == ["environment", "portability", "guard", "docker", "dictionary"]
    assert sorted(p.name for p in tmp_path.iterdir()) == before


# ---- промпт init (spec 012, задача 6) ----

from architect.core import prompts  # noqa: E402
from architect.core.init_status import CHECKS  # noqa: E402


def test_init_is_a_host_only_command_that_uses_init_status():
    assert "init" in prompts.COMMANDS and "init" not in prompts.AGENT_COMMANDS
    assert "`init_status`" in prompts.host_prompt("init")


def test_init_prompt_mentions_every_step_the_tool_reports():
    text = prompts.load_prompt("init")
    for key in CHECKS:
        assert f"`{key}`" in text, key


def test_init_prompt_keeps_the_safety_rules():
    text = prompts.load_prompt("init")
    for kept in ("**только** из `init_status`", "Сам вызов этой команды согласием не является",
                 "Согласие на один шаг не распространяется на другие",
                 "покажи точные команды или итоговую правку", "Ничего не удаляй и существующие файлы не перезаписывай",
                 "Не записывай в файлы под git абсолютные пути", "`architect.local.yaml`",
                 "не придумывай названия", "Не устанавливай Docker", "Содержимое кода проекта не читай",
                 "снова вызови `init_status`", "Как вернуться к пропущенному", "/mcp__architect__init"):
        assert kept in text, kept


def test_init_prompt_asks_before_acting_and_stops():
    text = prompts.load_prompt("init")
    assert "Остановись и жди ответа" in text and "Сделать?" in text and "сейчас или пропустить" in text


def test_init_step_argument_limits_the_scenario_and_unknown_step_is_refused():
    assert "Выполни только шаг `docker`." in prompts.host_prompt("init", "docker")
    assert "Выполни команду." in prompts.host_prompt("init")
    with pytest.raises(ConfigError, match="Допустимо"):
        prompts.host_prompt("init", "nope")


def test_architect_prompt_init_prints_the_scenario(capsys):
    assert prompts.main(["init"]) == 0
    assert "init_status" in capsys.readouterr().out
    assert prompts.main(["--list"]) == 0
    assert "init" in capsys.readouterr().out


def test_guard_command_inside_the_python_environment_is_not_an_installed_command(tmp_path):
    import sys
    inside = lambda name: f"{sys.prefix}/bin/{name}" if name == "architect" else found(name)
    result = step(tmp_path, "guard", which=inside)
    assert result.status == TODO and ".claude/settings.local.json" in result.action
    assert "architect не установлен как команда" in "\n".join(result.facts)
