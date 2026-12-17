"""Режим хоста: MCP-сервер архитектора для Claude Code и Codex (spec 003, ADR 0011/0012).

Хост приносит модель и вход пользователя; мы даём инструменты `read_dsl`, `read_structure`, `scan`, `clean_list`, `init_status`, `validate`, `inspect`.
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

from architect.core.clean import CLEAN_LIST
from architect.core.config import ConfigError, CoreConfig, McpConfig, load_project_config
from architect.core.gateway import MaskingError, build_masker
from architect.core.init_status import INIT_STATUS
from architect.core.mcp_client import McpSession
from architect.core.scan import SCAN
from architect.core.structure import make_read_structure
from architect.core.structurizr import structurizr_tools
from architect.core.prompts import COMMANDS, DESCRIPTIONS, STEP_COMMANDS, TEXT_COMMANDS, host_prompt
from architect.core.tools import ToolSet, make_read_dsl

# Codex гарантированно читает только первые 512 символов — держим текст коротким и самодостаточным
INSTRUCTIONS = (
    "Инструменты для работы с архитектурной моделью Structurizr DSL проекта. Путь всегда относительно корня проекта. "
    "read_dsl возвращает всю модель одним текстом (директивы !include развёрнуты), validate проверяет её через "
    "Structurizr, inspect возвращает замечания по качеству модели, scan показывает, где в файлах лежат чувствительные данные, read_structure — структуру docker-compose, "
    "Dockerfile и конфигов без значений, clean_list — файлы, созданные агентом, init_status — состояние настройки проекта."
)
# 25 000 токенов (лимит вывода MCP в Claude Code по умолчанию) × 2–3 символа на токен, с запасом
DEFAULT_MAX_OUTPUT_CHARS = 60_000
MIN_MAX_OUTPUT_CHARS = 100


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

    def call(arguments):
        try:
            result = tools.run(project, name, arguments, masker)
        except MaskingError as e:  # fail-closed: ничего не отправлено; сервер остаётся жить
            raise ToolError(str(e)) from None
        if result.error:
            raise ToolError(result.text)
        # ответ внешнего сервиса пришёл с заглушками: хосту отдаём настоящие значения (ADR 0012)
        return masker.unmask(result.text) if tool.external else result.text

    properties = tool.spec["function"]["parameters"]["properties"]
    if name == "clean_list":  # путь не задаётся, смотрим только structurizr/ в корне проекта
        async def handler() -> str:
            return await anyio.to_thread.run_sync(call, {})
    elif name == "init_status":  # шаг необязателен
        async def handler(step: Annotated[str, Field(description=properties["step"]["description"])] = "") -> str:
            return await anyio.to_thread.run_sync(call, {"step": step})
    elif name == "scan":
        async def handler(path: Annotated[str, Field(description="файл или папка внутри проекта; по умолчанию весь проект")] = ".") -> str:
            return await anyio.to_thread.run_sync(call, {"path": path})
    else:
        Path_ = Annotated[str, Field(description=properties["path"]["description"])]

        async def handler(path: Path_) -> str:
            return await anyio.to_thread.run_sync(call, {"path": path})
    server.add_tool(handler, name=name, description=description)


def _register_prompts(server, remote_enabled):
    """Команды как MCP-промпты: в Claude Code это слэш-команды /mcp__architect__<команда>."""
    def make(command):
        description = DESCRIPTIONS[command]
        if command in TEXT_COMMANDS:
            @server.prompt(name=command, description=description)
            def with_text(text: Annotated[str, Field(description="текст пользователя для команды")]) -> str:
                return host_prompt(command, text)
        elif command in STEP_COMMANDS:
            @server.prompt(name=command, description=description)
            def with_step(step: Annotated[str, Field(description="один шаг: environment, portability, guard, styles, docker, dictionary; без него все")] = "") -> str:
                return host_prompt(command, step)
        else:
            @server.prompt(name=command, description=description)
            def without_text() -> str:
                return host_prompt(command)

    for command in COMMANDS:
        if command == "validate" and not remote_enabled:  # без удалённого сервиса проверять нечем
            continue
        make(command)


def build_server(project, config: CoreConfig, masker, remote_enabled=True, max_output_chars=DEFAULT_MAX_OUTPUT_CHARS):
    """Собрать сервер. Возвращает (сервер, удалённый клиент или None) — второй нужно закрыть при выходе."""
    tools = ToolSet(make_read_dsl(max_output_chars), make_read_structure(max_output_chars), SCAN, CLEAN_LIST, INIT_STATUS)
    remote = None
    if remote_enabled:
        remote = LazyRemote(config.mcp or McpConfig())
        for tool in structurizr_tools(remote):
            tools.add(tool)
    server = MCPServer("architect", instructions=INSTRUCTIONS)
    for name in tools.names:
        _register(server, tools, name, project, masker)
    _register_prompts(server, remote_enabled)
    return server, remote


def _output_limit(value):
    number = int(value)
    if number < MIN_MAX_OUTPUT_CHARS:
        raise argparse.ArgumentTypeError(f"не меньше {MIN_MAX_OUTPUT_CHARS}")
    return number


def build_parser():
    parser = argparse.ArgumentParser(
        prog="architect mcp",
        description="MCP-сервер архитектора для Claude Code и Codex (stdio). Инструменты: read_dsl, read_structure, scan, clean_list, validate, inspect; "
                    "команды — как MCP-промпты.")
    parser.add_argument("--project", default=".", help="корень проекта (по умолчанию текущая папка); вне него сервер ничего не читает")
    parser.add_argument("--config", default=None, help="architect.yaml (секции masking и mcp)")
    parser.add_argument("--no-remote", action="store_true",
                        help="не использовать удалённый Structurizr: инструменты validate и inspect не регистрируются")
    parser.add_argument("--max-output-chars", type=_output_limit, default=DEFAULT_MAX_OUTPUT_CHARS, metavar="N",
                        help=f"предел размера вывода read_dsl в символах (по умолчанию {DEFAULT_MAX_OUTPUT_CHARS}: "
                             "укладывается в лимит вывода MCP Claude Code в 25 000 токенов)")
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)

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

    server, remote = build_server(project, config, masker, remote_enabled=not args.no_remote,
                                  max_output_chars=args.max_output_chars)
    try:
        server.run()  # stdio; завершается, когда хост закрывает ввод
    finally:
        if remote is not None:
            remote.close()
    return 0
