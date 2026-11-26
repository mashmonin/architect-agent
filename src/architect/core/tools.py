"""Инструменты агента: реестр (ToolSet) и встроенный read_file с песочницей."""
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from architect.core.dsl import DslError, flatten

MAX_FILE_CHARS = 100_000  # защита от огромных файлов в контексте модели


class ToolError(Exception):
    """Инструмент не смог выполнить запрос; текст покажем модели, чтобы она могла исправиться."""


@dataclass
class ToolResult:
    text: str
    dsl: bool = False  # True только для содержимого .dsl-файла: так маскирование понимает, где код (ADR 0006)
    error: bool = False  # результат — сообщение об ошибке (MCP-сервер помечает его как ошибку инструмента)


@dataclass
class Tool:
    spec: dict          # описание для модели (формат OpenAI tools)
    run: Callable       # run(project: Path, args: dict, masker) -> ToolResult; ошибки — ToolError
    external: bool = False  # отправляет данные наружу (MCP): без маскера не выполняется (ADR 0007)

    @property
    def name(self):
        return self.spec["function"]["name"]


class ToolSet:
    """Набор инструментов, доступных агенту."""

    def __init__(self, *tools):
        self._tools = {}
        for tool in tools:
            self.add(tool)

    def add(self, tool: Tool):
        if tool.name in self._tools:
            raise ValueError(f"Инструмент {tool.name!r} уже есть в наборе")
        self._tools[tool.name] = tool

    def get(self, name):
        return self._tools.get(name)

    @property
    def names(self):
        return list(self._tools)

    @property
    def specs(self):
        return [t.spec for t in self._tools.values()]

    def run(self, project, name, args, masker=None) -> ToolResult:
        """Выполнить инструмент по имени. Ошибки возвращаем текстом — модель сможет исправиться."""
        tool = self._tools.get(name)
        try:
            if tool is None:
                raise ToolError(f"неизвестный инструмент {name!r}")
            if tool.external and masker is None:  # fail-closed: наружу только через маскирование
                raise ToolError(f"инструмент {name!r} отправляет данные наружу, а маскирование не настроено — отказ")
            return tool.run(Path(project), args, masker)
        except ToolError as e:
            return ToolResult(f"Ошибка: {e}", error=True)  # текст ошибки — не DSL, даже если путь заканчивается на .dsl


# ---- read_file ----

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


def _run_read_file(project, args, masker):
    path = args.get("path", "")
    return ToolResult(read_file(project, path), dsl=path.lower().endswith(".dsl"))


READ_FILE = Tool(
    spec={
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
    },
    run=_run_read_file,
)


# ---- read_dsl ----

def _run_read_dsl(project, args, masker):
    try:
        text = flatten(project, args.get("path", "")).text
    except DslError as e:
        raise ToolError(str(e)) from None
    if len(text) > MAX_FILE_CHARS:
        text = text[:MAX_FILE_CHARS] + "\n... [модель обрезана]"
    return ToolResult(text, dsl=True)  # это код DSL: маскируется в DSL-режиме (ADR 0006)


READ_DSL = Tool(
    spec={
        "type": "function",
        "function": {
            "name": "read_dsl",
            "description": "Прочитать архитектурную модель Structurizr DSL целиком одним текстом: главный .dsl-файл "
                           "с автоматически развёрнутыми директивами !include (только файлы внутри проекта). Используй, "
                           "чтобы узнать элементы, связи, теги и представления, вместо чтения файлов по одному. "
                           "Ничего не отправляет наружу.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "description": "главный файл, например structurizr/workspace.dsl"}},
                "required": ["path"],
            },
        },
    },
    run=_run_read_dsl,
)


def default_tools() -> ToolSet:
    return ToolSet(READ_FILE, READ_DSL)


def run_tool(project, name, args, masker=None) -> ToolResult:
    """Выполнить инструмент из набора по умолчанию (read_file)."""
    return default_tools().run(project, name, args, masker)
