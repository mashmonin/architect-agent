"""Как запускать сервер и хук-сторож на этой машине: путь к клону и команды (spec 011, 012).

Общая часть для `architect setup` (cli) и `init_status` (ядро). Ничего не пишет и не запускает.
"""
from pathlib import Path

SERVER_NAME = "architect"
PROJECT_ARG = "${CLAUDE_PROJECT_DIR:-.}"  # Claude Code подставляет папку открытого проекта; в Codex сервер запускается в ней же


def find_clone(start=None):
    """Папка клона (там, где pyproject.toml проекта architect-agent) или None, если пакет установлен как библиотека."""
    folder = Path(start or __file__).resolve()
    for parent in folder.parents:
        pyproject = parent / "pyproject.toml"
        if pyproject.is_file() and 'name = "architect-agent"' in pyproject.read_text(encoding="utf-8", errors="replace"):
            return parent
    return None


def server_command(clone, project_arg=PROJECT_ARG):
    """Команда запуска сервера: `uv run --project <клон> architect mcp ...`, а без клона — `architect` из PATH."""
    tail = ["architect", "mcp", "--project", project_arg]
    return ["uv", "run", "--project", str(clone), *tail] if clone else tail


def guard_command(clone):
    return ["uv", "run", "--project", str(clone), "architect", "guard"] if clone else ["architect", "guard"]


def hook_settings(clone):
    """Фрагмент `.claude/settings*.json`: хук-сторож на Read. Путь к клону (если он есть) — только в нём."""
    command = guard_command(clone)
    return {"hooks": {"PreToolUse": [{"matcher": "Read", "hooks": [
        {"type": "command", "command": command[0], "args": command[1:], "onFailure": "block"}]}]}}
