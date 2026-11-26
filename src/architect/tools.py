"""Инструменты агента. Сейчас один: read_file с песочницей."""
from dataclasses import dataclass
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


class ToolError(Exception):
    """Инструмент не смог выполнить запрос; текст покажем модели, чтобы она могла исправиться."""


@dataclass
class ToolResult:
    text: str
    dsl: bool = False  # True только для содержимого .dsl-файла: так маскирование понимает, где код (ADR 0006)


def read_file(project: Path, path: str) -> str:
    """Прочитать файл, только если он внутри директории проекта (--project)."""
    root = Path(project).resolve()
    target = (root / path).resolve()  # resolve убирает '..' и раскрывает симлинки
    if not target.is_relative_to(root):
        raise ToolError(f"путь {path!r} вне директории проекта")
    if not target.is_file():
        raise ToolError(f"файл {path!r} не найден")
    text = target.read_text(encoding="utf-8", errors="replace")
    if len(text) > MAX_FILE_CHARS:
        text = text[:MAX_FILE_CHARS] + "\n... [файл обрезан]"
    return text


def run_tool(project: Path, name: str, args: dict) -> ToolResult:
    """Выполнить инструмент по имени. Ошибки возвращаем текстом — модель сможет исправиться."""
    try:
        if name == "read_file":
            path = args.get("path", "")
            return ToolResult(read_file(project, path), dsl=path.lower().endswith(".dsl"))
        raise ToolError(f"неизвестный инструмент {name!r}")
    except ToolError as e:
        return ToolResult(f"Ошибка: {e}")  # текст ошибки — не DSL, даже если путь заканчивается на .dsl
