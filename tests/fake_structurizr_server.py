"""Фейковый удалённый Structurizr для тестов MCP-сервера: записывает всё, что получил (без сети)."""
import json
import sys

from mcp.server.mcpserver import MCPServer

RECORD = sys.argv[sys.argv.index("--record") + 1] if "--record" in sys.argv else None
mcp = MCPServer("fake-remote-structurizr")


def record(tool, dsl):
    if RECORD:
        with open(RECORD, "a", encoding="utf-8") as f:
            f.write(json.dumps({"tool": tool, "dsl": dsl}, ensure_ascii=False) + "\n")


@mcp.tool()
def validate(dsl: str) -> str:
    record("validate", dsl)
    for number, line in enumerate(dsl.splitlines(), 1):
        if "BROKEN" in line:
            return f'The destination element "x" does not exist at line {number}: {line.strip()}'
    return "OK"


@mcp.tool()
def inspect(dsl: str) -> str:
    record("inspect", dsl)
    return json.dumps(["ERROR: example finding"])


if __name__ == "__main__":
    mcp.run()
