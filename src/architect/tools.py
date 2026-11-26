"""Инструменты агента. Сейчас один: read_file с песочницей."""
from pathlib import Path

MAX_FILE_CHARS = 100_000  # защита от огромных файлов в контексте модели

# Описание инструмента для модели (формат OpenAI tools)
TOOL_SPECS = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Прочитать текстовый файл проекта. Путь — относительно корня проекта.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "description": "например, structurizr/workspace.dsl"}},
                "required": ["path"],
            },
        },
    }
]


def read_file(project: Path, path: str) -> str:
    """Прочитать файл, только если он внутри директории проекта (--project)."""
    root = Path(project).resolve()
    target = (root / path).resolve()  # resolve убирает '..' и раскрывает симлинки
    if not target.is_relative_to(root):
        return f"Ошибка: путь {path!r} вне директории проекта"
    if not target.is_file():
        return f"Ошибка: файл {path!r} не найден"
    text = target.read_text(encoding="utf-8", errors="replace")
    if len(text) > MAX_FILE_CHARS:
        text = text[:MAX_FILE_CHARS] + "\n... [файл обрезан]"
    return text


def run_tool(project: Path, name: str, args: dict) -> str:
    """Выполнить инструмент по имени. Ошибки возвращаем текстом — модель сможет исправиться."""
    if name == "read_file":
        return read_file(project, args.get("path", ""))
    return f"Ошибка: неизвестный инструмент {name!r}"
