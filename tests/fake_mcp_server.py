"""Крошечный stdio-MCP-сервер для тестов McpSession (без сети)."""
import time

from mcp.server.mcpserver import MCPServer

mcp = MCPServer("fake-structurizr")


@mcp.tool()
def validate(dsl: str) -> str:
    return "OK" if "ok" in dsl else f"The destination element does not exist at line 2: {dsl[:30]}"


@mcp.tool()
def inspect(dsl: str) -> str:
    raise ValueError("не получилось")  # сервер сообщит isError=True


@mcp.tool()
def slow(dsl: str) -> str:
    time.sleep(30)
    return "поздно"


if __name__ == "__main__":
    mcp.run()
