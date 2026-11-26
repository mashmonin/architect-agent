"""Инструменты validate(path) / inspect(path) поверх MCP Structurizr (ADR 0007).

Модель передаёт только путь. DSL собираем и маскируем мы: склейка !include внутри проекта,
маскирование в DSL-режиме, отправка в MCP. Ответ сервера возвращаем как есть, плюс расшифровка
номеров строк. Без маскера инструмент не выполняется (external=True).
"""
from contextlib import contextmanager

from architect.core.dsl import DslError, flatten
from architect.core.mcp_client import McpError, McpSession
from architect.core.tools import Tool, ToolError, ToolResult, default_tools

# белый список: остальные инструменты сервера (parse, export-*) агенту не нужны
TOOLS = {
    "validate": "Проверить модель Structurizr DSL через MCP. Путь — к главному .dsl-файлу проекта; "
                "директивы !include разворачиваются автоматически. Вернёт ответ сервера как есть.",
    "inspect": "Проверка качества модели Structurizr DSL через MCP: возвращает СПИСОК ЗАМЕЧАНИЙ (рекомендации по "
               "документации, представлениям и т.п., строки начинаются с ERROR:), а НЕ структуру модели. Чтобы узнать "
               "элементы и связи, используй read_dsl. Путь — к главному .dsl-файлу; !include разворачиваются.",
}


def _spec(name, description):
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object",
                       "properties": {"path": {"type": "string", "description": "например, structurizr/workspace.dsl"}},
                       "required": ["path"]}}}


def _make_run(name, mcp):
    def run(project, args, masker):
        if masker is None:  # ToolSet уже не пустит, но здесь тоже fail-closed
            raise ToolError("маскирование не настроено — отказ")
        try:
            flat = flatten(project, args.get("path", ""))
        except DslError as e:
            raise ToolError(str(e)) from None
        payload = masker.mask(flat.text, dsl=True)  # MaskingError не перехватываем: агент должен остановиться
        try:
            result = mcp.call(name, {"dsl": payload})
        except McpError as e:
            raise ToolError(str(e)) from None
        return ToolResult(flat.annotate(result.text))
    return run


def structurizr_tools(mcp):
    """validate и inspect для открытой McpSession (или любого объекта с методом call)."""
    return [Tool(_spec(name, description), _make_run(name, mcp), external=True)
            for name, description in TOOLS.items()]


@contextmanager
def open_tools(mcp_config, notify=None):
    """ToolSet агента: read_file и, если настроен и доступен MCP, validate/inspect.

    Недоступный MCP не роняет запуск: предупреждаем и работаем без этих инструментов.
    """
    notify = notify or (lambda text: None)
    tools = default_tools()
    if mcp_config is None:
        yield tools
        return
    session = McpSession(mcp_config.command, mcp_config.args, timeout=mcp_config.timeout)
    try:
        session.__enter__()
    except McpError as e:
        notify(f"⚠️ MCP Structurizr недоступен, validate/inspect работать не будут: {e}")
        yield tools
        return
    try:
        missing = [n for n in TOOLS if n not in session.tool_names]
        if missing:
            notify(f"⚠️ MCP-сервер не предоставляет инструменты: {', '.join(missing)}")
        for tool in structurizr_tools(session):
            if tool.name in session.tool_names:
                tools.add(tool)
        yield tools
    finally:
        session.__exit__(None, None, None)
