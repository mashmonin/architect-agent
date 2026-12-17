"""`architect setup` (spec 011, задача 3): печатает команду, без --apply ничего не меняет, чужое не перезаписывает."""
import subprocess
from pathlib import Path

import json

from architect.cli.setup import claude_command, codex_snippet, find_clone, hook_settings, main, server_command

CLONE = Path("/clone/architect-agent")


class Host:
    """Подмена which/run: запоминает, какие команды хотели выполнить."""

    def __init__(self, claude=True, connected=False, add_code=0):
        self.claude, self.connected, self.add_code, self.calls = claude, connected, add_code, []

    def which(self, name):
        return f"/bin/{name}" if name != "claude" or self.claude else None

    def run(self, command, **kw):
        self.calls.append(command)
        code = (0 if self.connected else 1) if command[:3] == ["claude", "mcp", "get"] else self.add_code
        return subprocess.CompletedProcess(command, code, stdout="", stderr="ошибка хоста" if code else "")


def setup(argv, host=None, clone=CLONE):
    host, lines = host or Host(), []
    code = main(argv, which=host.which, run=host.run, clone=clone, out=lines.append)
    return code, "\n".join(lines), host


def test_claude_command_is_user_scope_with_the_clone_path():
    command = claude_command(CLONE)
    assert command[:6] == ["claude", "mcp", "add", "--scope", "user", "architect"] and command[6] == "--"
    assert command[7:] == ["uv", "run", "--project", str(CLONE), "architect", "mcp", "--project", "${CLAUDE_PROJECT_DIR:-.}"]


def test_without_a_clone_the_architect_command_from_path_is_used():
    assert server_command(None)[0] == "architect" and "--project" in server_command(None)
    assert "uv" not in server_command(None)


def test_codex_snippet_has_timeouts_and_the_clone_path():
    text = codex_snippet(CLONE)
    assert "[mcp_servers.architect]" in text and str(CLONE) in text and "tool_timeout_sec = 180" in text


def test_default_run_only_prints_and_executes_nothing():
    code, output, host = setup([])
    assert code == 0 and host.calls == []
    assert str(CLONE) in output and "claude mcp add --scope user architect" in output
    assert "'${CLAUDE_PROJECT_DIR:-.}'" in output  # в кавычках, чтобы оболочка не раскрыла
    assert "Ничего не изменено" in output


def test_apply_connects_claude_once_and_prints_next_step():
    code, output, host = setup(["--apply"])
    assert code == 0 and host.calls[-1] == claude_command(CLONE) and "/mcp__architect__init" in output


def test_apply_does_not_overwrite_an_existing_server():
    code, output, host = setup(["--apply"], Host(connected=True))
    assert code == 0 and all(c[:3] != ["claude", "mcp", "add"] for c in host.calls)
    assert "уже подключён" in output and "claude mcp remove architect --scope user" in output


def test_apply_without_claude_is_an_error_with_a_hint():
    code, output, host = setup(["--apply"], Host(claude=False))
    assert code == 1 and host.calls == [] and "claude не найдена" in output


def test_failed_claude_command_is_reported():
    code, output, _ = setup(["--apply"], Host(add_code=2))
    assert code == 1 and "ошибка хоста" in output


def test_find_clone_finds_this_repository_and_nothing_in_an_empty_place(tmp_path):
    assert (find_clone() / "pyproject.toml").is_file()
    assert find_clone(tmp_path / "x.py") is None


def test_setup_is_routed_by_the_dispatcher_without_the_llm_side():
    done = subprocess.run(["uv", "run", "architect", "setup"], capture_output=True, text=True)
    assert done.returncode == 0 and "Ничего не изменено" in done.stdout


def test_hook_option_prints_valid_json_with_the_clone_path_and_runs_nothing():
    code, output, host = setup(["--hook"])
    data = json.loads(output)
    hook = data["hooks"]["PreToolUse"][0]["hooks"][0]
    assert code == 0 and host.calls == []
    assert hook["args"] == ["run", "--project", str(CLONE), "architect", "guard"] and hook["onFailure"] == "block"


def test_hook_without_a_clone_uses_the_command_from_path():
    hook = hook_settings(None)["hooks"]["PreToolUse"][0]["hooks"][0]
    assert hook["command"] == "architect" and hook["args"] == ["guard"]
