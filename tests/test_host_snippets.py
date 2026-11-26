"""Сниппеты подключения к хостам и подкоманда `architect prompt` (spec 003, B5)."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    import tomli as tomllib

from architect.core import prompts
from architect.core.config import ConfigError
from architect.mcp_server.server import build_parser

REPO = Path(__file__).resolve().parents[1]
SNIPPETS = REPO / "examples" / "host-mode"


def after_mcp(args):
    """Аргументы сервера из сниппета: всё после слова `mcp`, с подстановкой переменной Claude Code."""
    rest = args[args.index("mcp") + 1:]
    return [a.replace("${CLAUDE_PROJECT_DIR:-.}", ".") for a in rest]


# ---- Claude Code: .mcp.json ----

def claude_entry():
    data = json.loads((SNIPPETS / "claude-code.mcp.json").read_text(encoding="utf-8"))
    return data["mcpServers"]["architect"]


def test_claude_snippet_is_stdio_and_uses_the_project_dir_variable_with_a_default():
    entry = claude_entry()
    assert "type" not in entry or entry["type"] == "stdio"        # без type — stdio (документация Claude Code)
    assert "${CLAUDE_PROJECT_DIR:-.}" in entry["args"]            # переменная требует значения по умолчанию


def test_claude_snippet_arguments_are_accepted_by_the_real_server_parser():
    parsed = build_parser().parse_args(after_mcp(claude_entry()["args"]))
    assert parsed.project == "."


# ---- Codex: config.toml ----

def codex_entry():
    data = tomllib.loads((SNIPPETS / "codex-config.toml").read_text(encoding="utf-8"))
    return data["mcp_servers"]["architect"]


def test_codex_snippet_raises_the_default_timeouts_for_the_first_remote_call():
    entry = codex_entry()
    assert entry["startup_timeout_sec"] >= 30       # по умолчанию 10
    assert entry["tool_timeout_sec"] >= 120         # по умолчанию 60; первый validate запускает npx


def test_codex_snippet_arguments_are_accepted_by_the_real_server_parser():
    assert build_parser().parse_args(after_mcp(codex_entry()["args"])).project == "."


def test_both_snippets_launch_the_same_command_line():
    assert claude_entry()["command"] == codex_entry()["command"]
    assert "architect" in claude_entry()["args"] and "architect" in codex_entry()["args"]


# ---- Codex: AGENTS.md (у Codex нет MCP-промптов) ----

def test_agents_snippet_names_every_tool_and_points_to_the_prompt_command():
    text = (SNIPPETS / "AGENTS.md.snippet").read_text(encoding="utf-8")
    for name in ("read_dsl", "validate", "inspect", "scan"):
        assert name in text
    assert "architect prompt" in text and len(text.splitlines()) <= 40


# ---- документация ----

def test_host_mode_doc_states_where_data_goes_and_the_limits_of_masking():
    text = (REPO / "docs" / "host-mode.md").read_text(encoding="utf-8")
    for must in ("mcp.structurizr.com", "Claude Code", "Codex", "--no-remote", "--max-output-chars", "scan"):
        assert must in text, must
    assert "не гарантия" in text or "не гарантирует" in text


# ---- architect prompt ----

def test_host_prompt_text_commands_require_text():
    with pytest.raises(ConfigError):
        prompts.host_prompt("increment", "  ")
    assert "Нужен отчёт" in prompts.host_prompt("requirements", "Нужен отчёт")


def test_prompt_subcommand_prints_the_command_prompt(capsys):
    assert prompts.main(["validate"]) == 0
    assert prompts.load_prompt("validate").strip() in capsys.readouterr().out


def test_prompt_subcommand_lists_commands_with_descriptions(capsys):
    assert prompts.main(["--list"]) == 0
    out = capsys.readouterr().out
    for command in prompts.COMMANDS:
        assert command in out


def test_prompt_subcommand_rejects_unknown_command(capsys):
    assert prompts.main(["deploy"]) == 2 and "Неизвестная команда" in capsys.readouterr().err


def test_dispatcher_routes_prompt_without_litellm():
    code = ("import sys; sys.modules['litellm'] = None; from architect.main import main; "
            "sys.exit(main(['prompt', 'analyze']))")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 0 and prompts.load_prompt("analyze").strip() in done.stdout
