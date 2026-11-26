"""Промпты команд — данные (конституция п.2); общие для автономного режима и MCP-промптов хоста."""
from pathlib import Path

from architect.core.config import PACKAGE_DIR, ConfigError

PROMPTS_DIR = PACKAGE_DIR / "prompts"  # данные пакета (ADR 0015)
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


DESCRIPTIONS = {
    "validate": "Проверить модель Structurizr DSL через сервис Structurizr",
    "analyze": "Описать текущую архитектуру: сводка и таблица контейнеров",
    "requirements": "Превратить описание потребности в структурированную системную аналитику",
    "increment": "Предложить изменение модели: сводка, таблица и DSL-блоки (файлы не меняются)",
}
TEXT_COMMANDS = ("requirements", "increment")  # принимают текст от пользователя

_HOST_NOTE = ("Примечание для хоста: инструмент `read_file` из текста выше — это ваш собственный инструмент чтения "
              "файлов; инструменты `read_dsl`, `validate`, `inspect` и `scan` предоставляет MCP-сервер architect.")


def host_prompt(command: str, text: str | None = None) -> str:
    """Промпт команды для хоста (MCP-промпт или `architect prompt`): текст команды + ввод пользователя."""
    body = load_prompt(command).rstrip()
    if command in TEXT_COMMANDS:
        if not (text or "").strip():
            raise ConfigError(f"Для команды {command} нужен текст")
        return f"{body}\n\n---\n\n{_HOST_NOTE}\n\n## Входные данные от пользователя\n\n{text.strip()}\n"
    return f"{body}\n\n---\n\n{_HOST_NOTE}\n\nВыполни команду.\n"


def main(argv=None) -> int:
    """`architect prompt <команда>` — напечатать промпт (для хостов без MCP-промптов); `--list` — перечислить."""
    import argparse
    import sys
    parser = argparse.ArgumentParser(prog="architect prompt",
                                     description="Напечатать промпт команды, чтобы вставить его в любого агента.")
    parser.add_argument("command", nargs="?", help="; ".join(COMMANDS))
    parser.add_argument("--list", action="store_true", help="перечислить команды")
    args = parser.parse_args(argv)
    if args.list or not args.command:
        for name in COMMANDS:
            print(f"{name:<13} {DESCRIPTIONS[name]}")
        return 0
    try:
        print(load_prompt(args.command))
    except ConfigError as e:
        print(f"Ошибка: {e}", file=sys.stderr)
        return 2
    return 0
