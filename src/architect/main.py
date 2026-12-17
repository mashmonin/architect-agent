"""Точка входа `architect`: выбирает режим (ADR 0011).

Модули автономного режима (а с ними litellm) загружаются только когда команда им нужна:
пользователь режима хоста может поставить лёгкий пакет без extra [agent].
"""
import sys

AGENT_EXTRA_HINT = ("Эта команда относится к автономному режиму и требует LiteLLM. "
                    "Установите: pip install 'architect-agent[agent]'")


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv and argv[0] == "mcp":
        return _run_mcp(argv[1:])
    if argv and argv[0] == "init":  # создать architect.yaml в текущей папке: ядро, LiteLLM не нужен
        from architect.core.init import main as init_main
        return init_main(argv[1:])
    if argv and argv[0] == "setup":  # подключение сервера к хосту: ядро, LiteLLM не нужен
        from architect.cli.setup import main as setup_main
        return setup_main(argv[1:])
    if argv and argv[0] == "guard":  # хук-сторож для Claude Code: ядро, LiteLLM не нужен
        from architect.core.guard import main as guard_main
        return guard_main(argv[1:])
    if argv and argv[0] == "prompt":  # печать промпта команды: ядро, LiteLLM не нужен
        from architect.core.prompts import main as prompt_main
        return prompt_main(argv[1:])
    if argv and argv[0] == "scan":  # сторож — часть ядра, LiteLLM не нужен
        from architect.core.scan import main as scan_main
        return scan_main(argv[1:])
    try:
        from architect.cli.app import main as cli_main
    except ModuleNotFoundError as e:
        if e.name == "litellm":
            print(f"Ошибка: {AGENT_EXTRA_HINT}", file=sys.stderr)
            return 1
        raise
    return cli_main(argv)


def _run_mcp(argv) -> int:
    """Режим хоста: MCP-сервер (stdio). LiteLLM ему не нужен."""
    from architect.mcp_server.server import main as mcp_main
    return mcp_main(argv)
