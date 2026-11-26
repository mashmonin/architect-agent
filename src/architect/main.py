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
    """Режим хоста. Сервер появится в задаче B2 (spec 003)."""
    print("Режим хоста (architect mcp) ещё не реализован: см. specs/003-host-mode-mcp.", file=sys.stderr)
    return 0
