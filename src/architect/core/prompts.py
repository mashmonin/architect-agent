"""Промпты команд — данные (конституция п.2); общие для автономного режима и MCP-промптов хоста."""
from pathlib import Path

from architect.core.config import PACKAGE_DIR, ConfigError
from architect.core.styles import load_dictionary

PROMPTS_DIR = PACKAGE_DIR / "prompts"  # данные пакета (ADR 0015)
COMMANDS = ("validate", "analyze", "requirements", "increment", "discover", "clean")
HOST_ONLY_COMMANDS = ("discover", "clean")  # меняют файлы, а это умеет только хост (ADR 0018, 0022)
AGENT_COMMANDS = tuple(c for c in COMMANDS if c not in HOST_ONLY_COMMANDS)  # команды автономного режима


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
    return _fill_styles(text)


def _fill_styles(text: str) -> str:
    """Подставить данные словаря стилей вместо меток: в промптах теги не дублируются (spec 005, 006)."""
    if "{{" not in text:
        return text
    dictionary = load_dictionary()
    containers = ", ".join(f"`{tag}`" for tag, kind in dictionary.kinds.items() if kind.applies == "container")
    return (text.replace("{{CONTAINER_TAGS}}", containers)
            .replace("{{STYLES_DSL}}", dictionary.render_styles_dsl().rstrip("\n")))


DESCRIPTIONS = {
    "validate": "Проверить модель Structurizr DSL через сервис Structurizr",
    "analyze": "Описать текущую архитектуру: сводка и таблица контейнеров",
    "requirements": "Превратить описание потребности в структурированную системную аналитику",
    "increment": "Предложить изменение модели: сводка, таблица и DSL-блоки (файлы не меняются)",
    "discover": "Изучить код проекта и создать папку structurizr/ с первой моделью (файлы пишет ваш агент)",
    "clean": "Убрать из проекта файлы архитектуры, созданные агентом: список, подтверждение, удаление",
}
TEXT_COMMANDS = ("requirements", "increment")  # принимают текст от пользователя

_HOST_NOTE = ("Примечание для хоста: инструмент `read_file` из текста выше — это ваш собственный инструмент чтения "
              "файлов; инструменты `read_dsl`, `read_structure`, `validate`, `inspect`, `scan` и `clean_list` предоставляет MCP-сервер architect.")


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
