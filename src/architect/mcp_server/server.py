"""Режим хоста: MCP-сервер архитектора для Claude Code и Codex (spec 003, ADR 0011/0012).

Хост приносит модель и вход пользователя; мы даём инструменты `read_dsl`, `scan`, `validate`, `inspect`.
Здесь нет ни LLM, ни учётных данных. Участок «наш сервер → удалённый Structurizr» маскируется
(ADR 0012): удалённый сервис видит заглушки, хост получает настоящие значения.
В stdout идёт только протокол MCP; всё остальное — в stderr.
"""
import argparse
import sys
import threading
from pathlib import Path
from typing import Annotated

import anyio
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from architect.core.config import DEFAULT_CONFIG, ConfigError, CoreConfig, MaskingConfig, McpConfig, load_core_config
from architect.core.gateway import MaskingError, build_masker
from architect.core.mcp_client import McpSession
from architect.core.scan import SCAN
from architect.core.structurizr import structurizr_tools
from architect.core.tools import READ_DSL, ToolSet

INSTRUCTIONS = (
    "Инструменты для работы с архитектурной моделью Structurizr DSL проекта. Путь всегда относительно корня проекта. "
    "read_dsl возвращает всю модель одним текстом (директивы !include развёрнуты), validate проверяет её через "
    "Structurizr, inspect возвращает замечания по качеству модели, scan показывает, где в файлах лежат чувствительные данные."
)


class LazyRemote:
    """Удалённый MCP Structurizr: подключаемся при первом вызове, а не при старте сервера.

    Запуск `npx` может занять секунды, и хост не должен ждать его при старте. Если подключиться не удалось,
    следующий вызов попробует снова.
    """

    def __init__(self, config: McpConfig):
        self.config = config
        self._session = None
        self._lock = threading.Lock()

    def call(self, name, arguments, timeout=None):
        with self._lock:
            if self._session is None:
                session = McpSession(self.config.command, self.config.args, timeout=self.config.timeout)
                session.__enter__()  # McpError пробрасывается: инструмент вернёт понятную ошибку
                self._session = session
        return self._session.call(name, arguments, timeout)

    def close(self):
        with self._lock:
            if self._session is not None:
                self._session.__exit__(None, None, None)
                self._session = None


def _register(server, tools, name, project, masker):
    tool = tools.get(name)
    description = tool.spec["function"]["description"]

    def call(path):
        try:
            result = tools.run(project, name, {"path": path}, masker)
        except MaskingError as e:  # fail-closed: ничего не отправлено; сервер остаётся жить
            raise ToolError(str(e)) from None
        if result.error:
            raise ToolError(result.text)
        # ответ внешнего сервиса пришёл с заглушками: хосту отдаём настоящие значения (ADR 0012)
        return masker.unmask(result.text) if tool.external else result.text

    Path_ = Annotated[str, Field(description="путь внутри проекта, например structurizr/workspace.dsl")]
    if name == "scan":
        async def handler(path: Annotated[str, Field(description="файл или папка внутри проекта; по умолчанию весь проект")] = ".") -> str:
            return await anyio.to_thread.run_sync(call, path)
    else:
        async def handler(path: Path_) -> str:
            return await anyio.to_thread.run_sync(call, path)
    server.add_tool(handler, name=name, description=description)


def build_server(project, config: CoreConfig, masker, remote_enabled=True):
    """Собрать сервер. Возвращает (сервер, удалённый клиент или None) — второй нужно закрыть при выходе."""
    tools = ToolSet(READ_DSL, SCAN)
    remote = None
    if remote_enabled:
        remote = LazyRemote(config.mcp or McpConfig())
        for tool in structurizr_tools(remote):
            tools.add(tool)
    server = MCPServer("architect", instructions=INSTRUCTIONS)
    for name in tools.names:
        _register(server, tools, name, project, masker)
    return server, remote


def load_project_config(project: Path, explicit=None) -> CoreConfig:
    """Конфиг: --config → <проект>/architect.yaml → общий architect.yaml (если есть) → значения по умолчанию."""
    if explicit:
        return load_core_config(explicit)
    for candidate in (project / "architect.yaml", DEFAULT_CONFIG):
        if candidate.is_file():
            return load_core_config(candidate)
    return CoreConfig(masking=MaskingConfig(terms_file=project / "masking.local.yaml"))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="architect mcp",
        description="MCP-сервер архитектора для Claude Code и Codex (stdio). Инструменты: read_dsl, scan, validate, inspect.")
    parser.add_argument("--project", default=".", help="корень проекта (по умолчанию текущая папка); вне него сервер ничего не читает")
    parser.add_argument("--config", default=None, help="architect.yaml (секции masking и mcp)")
    parser.add_argument("--no-remote", action="store_true",
                        help="не использовать удалённый Structurizr: инструменты validate и inspect не регистрируются")
    args = parser.parse_args(argv)

    project = Path(args.project).expanduser().resolve()
    try:
        if not project.is_dir():
            raise ConfigError(f"Проект не найден: {project}")
        config = load_project_config(project, args.config)
        masker = build_masker(config.masking.categories, config.masking.terms_file,
                              notify=lambda text: print(text, file=sys.stderr))
    except (ConfigError, MaskingError) as e:
        print(f"Ошибка: {e}", file=sys.stderr)
        return 2

    server, remote = build_server(project, config, masker, remote_enabled=not args.no_remote)
    try:
        server.run()  # stdio; завершается, когда хост закрывает ввод
    finally:
        if remote is not None:
            remote.close()
    return 0
