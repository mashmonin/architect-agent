"""Синхронная обёртка над SDK mcp: stdio-сервер (по умолчанию mcp-remote) в фоновом потоке (ADR 0007).

Цикл агента синхронный, SDK — асинхронный. Сессия живёт в одной долгоживущей корутине
(anyio требует входить в контекст и выходить из него в одной задаче), а вызовы идут в неё
из основного потока через run_coroutine_threadsafe.
"""
import asyncio
import os
import threading
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


class McpError(Exception):
    """Не удалось подключиться к MCP-серверу или получить ответ. В тексте нет содержимого запросов."""


@dataclass
class ToolInfo:
    """Инструмент сервера так, как его видит клиент: имя, описание для модели и JSON-схема аргументов."""
    name: str
    description: str
    input_schema: dict


@dataclass
class PromptInfo:
    """Промпт сервера (на стороне хоста — слэш-команда): имя, описание и аргументы (имя, обязательный ли)."""
    name: str
    description: str
    arguments: list


@dataclass
class McpResult:
    text: str
    is_error: bool


class McpSession:
    """with McpSession(command, args) as mcp: mcp.call("validate", {"dsl": ...})"""

    def __init__(self, command, args=(), timeout=60):
        self.command, self.args, self.timeout = command, list(args), timeout
        self._loop = self._thread = self._main_future = self._session = None
        self._tools, self._error = [], None  # _tools: список ToolInfo
        self._prompts = []
        self._ready = threading.Event()

    # ---- жизненный цикл ----

    def __enter__(self):
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, name="mcp-session", daemon=True)
        self._thread.start()
        self._main_future = asyncio.run_coroutine_threadsafe(self._main(), self._loop)
        if not self._ready.wait(self.timeout):
            self._shutdown()
            raise McpError(f"MCP-сервер не ответил за {self.timeout} с при подключении "
                           f"(команда: {self.command} {' '.join(self.args)})")
        if self._error is not None:
            error = self._error
            self._shutdown()
            raise McpError(f"Не удалось подключиться к MCP-серверу ({self.command}): {error}") from None
        return self

    def __exit__(self, *exc):
        self._shutdown()

    async def _main(self):
        errlog = open(os.devnull, "w")  # служебный вывод mcp-remote не нужен и не должен попасть в наш вывод
        try:
            params = StdioServerParameters(command=self.command, args=self.args)
            async with stdio_client(params, errlog=errlog) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    self._session = session
                    self._tools = [ToolInfo(t.name, t.description or "", t.input_schema)
                                   for t in (await session.list_tools()).tools]
                    try:  # у серверов без промптов метод может отсутствовать — это не ошибка
                        self._prompts = [PromptInfo(p.name, p.description or "",
                                                    [(a.name, bool(a.required)) for a in (p.arguments or [])])
                                         for p in (await session.list_prompts()).prompts]
                    except Exception:
                        self._prompts = []
                    self._stop = asyncio.Event()
                    self._ready.set()
                    await self._stop.wait()
        except BaseException as e:  # в том числе ExceptionGroup от anyio: показываем первопричину
            while getattr(e, "exceptions", None):
                e = e.exceptions[0]
            self._error = f"{type(e).__name__}: {e}" if str(e) else type(e).__name__
            self._ready.set()
        finally:
            errlog.close()

    def _shutdown(self):
        if self._loop is None:
            return
        try:
            if self._session is not None and self._main_future is not None:
                self._loop.call_soon_threadsafe(self._stop.set)
                try:
                    self._main_future.result(timeout=10)
                except Exception:
                    pass
            else:
                self._main_future.cancel()
        finally:
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join(timeout=10)
            self._session = None
            self._loop = None

    # ---- вызовы ----

    @property
    def tool_names(self):
        return [t.name for t in self._tools]

    @property
    def tools(self):
        return list(self._tools)

    @property
    def prompts(self):
        return list(self._prompts)

    def get_prompt(self, name, arguments=None) -> str:
        """Текст промпта (все сообщения подряд). Ошибка сервера — McpError."""
        if self._session is None:
            raise McpError("MCP-сессия не открыта")

        async def go():
            return await self._session.get_prompt(name, arguments)

        future = asyncio.run_coroutine_threadsafe(go(), self._loop)
        try:
            result = future.result(self.timeout)
        except Exception as e:
            raise McpError(f"Промпт {name} недоступен: {type(e).__name__}") from None
        return "\n".join(getattr(m.content, "text", "") for m in result.messages)

    def call(self, name, arguments, timeout=None) -> McpResult:
        if self._session is None:
            raise McpError("MCP-сессия не открыта")
        limit = timeout or self.timeout

        async def go():
            return await self._session.call_tool(name, arguments)

        future = asyncio.run_coroutine_threadsafe(go(), self._loop)
        try:
            result = future.result(limit)
        except FutureTimeout:
            future.cancel()
            raise McpError(f"MCP-инструмент {name} не ответил за {limit} с") from None
        except Exception as e:
            raise McpError(f"MCP-инструмент {name} вернул сбой: {type(e).__name__}") from None
        text = "".join(c.text for c in result.content if getattr(c, "text", None) is not None)
        is_error = bool(getattr(result, "is_error", None) or getattr(result, "isError", False))
        return McpResult(text, is_error)
