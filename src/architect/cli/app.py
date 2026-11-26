"""CLI: architect <команда> ... (ADR 0008)."""
import argparse
import sys
from pathlib import Path

from architect.cli import llm
from architect.cli.agent import run_agent
from architect.cli.config import load_config
from architect.cli.env import load_env
from architect.core.config import ConfigError, config_base_dir, default_config_path
from architect.core.prompts import load_prompt
from architect.core.gateway import MaskingError, build_masker
from architect.cli.llm import LLMError
from architect.cli.router import FallbackChat, resolve_chain
from architect.core.structurizr import open_tools

OK_MARKER, ERRORS_MARKER = "ошибок не найдено", "ошибки найдены"  # из формата вывода prompts/validate.md
RUN_COMMAND_MESSAGE = "Выполни команду."  # validate и analyze берут всё из промпта и проекта
TEXT_COMMANDS = {"requirements": "текст потребности", "increment": "описание архитектурного изменения"}


def build_parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--project", default=".", help="директория проекта (по умолчанию текущая); вне неё агент не читает")
    common.add_argument("--model", default=None, help="разовая смена модели (без fallback)")
    common.add_argument("--config", default=default_config_path(), help="файл конфигурации (по умолчанию ARCHITECT_CONFIG или architect.yaml)")

    parser = argparse.ArgumentParser(prog="architect", description="Агент архитектора: Structurizr DSL + любая LLM")
    sub = parser.add_subparsers(dest="command", required=True, metavar="команда")
    sub.add_parser("validate", parents=[common], help="проверить модель через MCP Structurizr")
    sub.add_parser("analyze", parents=[common], help="описать текущую архитектуру")
    for name, what in TEXT_COMMANDS.items():
        p = sub.add_parser(name, parents=[common], help={"requirements": "превратить потребность в системную аналитику",
                                                         "increment": "предложить изменение модели (файлы не меняются)"}[name])
        p.add_argument("text", help=f"{what}; «-» — читать из stdin")
    doctor = sub.add_parser("doctor", help="проверить настройку и подключение (данные проекта не отправляются)")
    doctor.add_argument("--config", default=default_config_path(), help="файл конфигурации (по умолчанию ARCHITECT_CONFIG или architect.yaml)")
    doctor.add_argument("--ping", action="store_true",
                        help="отправить каждой модели короткий тестовый запрос (тратит квоту; данных проекта в нём нет)")
    doctor.add_argument("--remote", action="store_true",
                        help="проверить рукопожатие с mcp.structurizr.com (данные проекта не отправляются)")
    return parser


def _warn(text):
    print(text, file=sys.stderr)


def _user_message(args):
    if args.command not in TEXT_COMMANDS:
        return RUN_COMMAND_MESSAGE
    text = sys.stdin.read() if args.text == "-" else args.text
    if not text.strip():
        raise ConfigError(f"Пустой {TEXT_COMMANDS[args.command]}")
    return text


def verify_validate(answer, tool_log, warn):
    """ADR 0009: приписать дословный ответ MCP и предупредить, если вердикт модели с ним расходится."""
    results = [result.text for name, _, result in tool_log if name == "validate"]
    if not results:
        warn("⚠️ Модель не вызывала validate: вердикту выше доверять нельзя")
        return answer
    mcp_answer = results[-1]
    mcp_ok = mcp_answer.strip() == "OK"
    if mcp_ok and ERRORS_MARKER in answer:
        warn("⚠️ Ответ модели расходится с MCP: сервер вернул OK, а модель пишет об ошибках. Доверяйте блоку «Ответ MCP»")
    elif not mcp_ok and OK_MARKER in answer:
        warn("⚠️ Ответ модели расходится с MCP: сервер нашёл ошибки, а модель пишет, что их нет. Доверяйте блоку «Ответ MCP»")
    return f"{answer}\n\n--- Ответ MCP (дословно) ---\n{mcp_answer}"


def run(args) -> str:
    project = Path(args.project).expanduser()
    if not project.is_dir():
        raise ConfigError(f"Проект не найден: {project}")
    cfg = load_config(args.config)
    load_env([Path.cwd() / ".env", config_base_dir(args.config) / ".env"])  # ключи провайдеров; значения нигде не печатаются
    chain = resolve_chain(cfg, args.command, args.model)
    messages = [{"role": "system", "content": load_prompt(args.command)},
                {"role": "user", "content": _user_message(args)}]
    masker = build_masker(cfg.masking.categories, cfg.masking.terms_file, notify=_warn)
    chat = FallbackChat(chain, notify=_warn, chat=llm.chat, settings_for=cfg.settings_for)  # llm.chat берём в момент вызова — удобно подменять в тестах
    tool_log = []
    with open_tools(cfg.mcp, notify=_warn) as tools:
        answer = run_agent(chain[0], messages, project, max_steps=cfg.max_steps,
                           chat=chat, masker=masker, tools=tools,
                           on_tool=lambda name, tool_args, result: tool_log.append((name, tool_args, result)))
    if args.command == "validate":
        answer = verify_validate(answer, tool_log, _warn)
    _warn(f"[модель: {chat.current}]")
    return answer


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "doctor":
        from architect.cli.doctor import main as doctor_main
        return doctor_main(args)
    try:
        print(run(args))
        return 0
    except (ConfigError, LLMError, MaskingError) as e:
        print(f"Ошибка: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Прервано", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
