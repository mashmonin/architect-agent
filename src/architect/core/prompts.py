"""Промпты команд — данные (конституция п.2); общие для автономного режима и MCP-промптов хоста."""
from pathlib import Path

from architect.core.config import ROOT, ConfigError

PROMPTS_DIR = ROOT / "prompts"
COMMANDS = ("validate", "analyze", "requirements", "increment")


def load_prompt(command: str, prompts_dir=PROMPTS_DIR) -> str:
    """Текст промпта команды из prompts/<команда>.md."""
    if command not in COMMANDS:
        raise ConfigError(f"Неизвестная команда {command!r} (есть: {', '.join(COMMANDS)})")
    path = Path(prompts_dir) / f"{command}.md"
    if not path.is_file():
        raise ConfigError(f"Промпт не найден: {path}")
    text = path.read_text(encoding="utf-8")
    if text.startswith("---\n") and "\n---\n" in text[4:]:  # служебный заголовок навыка Claude Code (name, description)
        text = text.split("\n---\n", 1)[1].lstrip("\n")
    return text
