"""`architect setup`: подключить сервер к хосту на пользовательском уровне (spec 011, ADR 0023).

Без --apply только печатает команду. С --apply выполняет её для Claude Code (`claude mcp add --scope user`):
запись идёт в пользовательские настройки хоста, путь к клону не попадает ни в репозиторий проекта, ни в git.
Чужое не перезаписываем: если сервер `architect` уже подключён, команда ничего не меняет.
Настройки Codex только печатаются: файл ~/.codex/config.toml мы не правим.
"""
import argparse
import json
import shlex
import shutil
import subprocess
import sys

from architect.core.hosting import SERVER_NAME, find_clone, hook_settings, server_command


def claude_command(clone):
    return ["claude", "mcp", "add", "--scope", "user", SERVER_NAME, "--", *server_command(clone)]


def codex_snippet(clone):
    args = ", ".join('"%s"' % a for a in server_command(clone, ".")[1:])
    return (f"[mcp_servers.{SERVER_NAME}]\ncommand = \"{server_command(clone)[0]}\"\nargs = [{args}]\n"
            "startup_timeout_sec = 30\ntool_timeout_sec = 180\n")


def shell_line(command):
    """Команда для вставки в терминал: `${...}` в кавычках, чтобы оболочка не раскрыла его раньше времени."""
    return " ".join(shlex.quote(part) for part in command)


def main(argv, *, which=shutil.which, run=subprocess.run, clone=None, out=print) -> int:
    parser = argparse.ArgumentParser(prog="architect setup", description="подключить сервер architect к Claude Code/Codex")
    parser.add_argument("--apply", action="store_true", help="выполнить команду для Claude Code (по умолчанию только печать)")
    parser.add_argument("--hook", action="store_true",
                        help="напечатать JSON хука-сторожа для .claude/settings.local.json проекта (ничего не записывает)")
    args = parser.parse_args(argv)
    clone = find_clone() if clone is None else (clone or None)
    if args.hook:
        out(json.dumps(hook_settings(clone), ensure_ascii=False, indent=2))
        return 0
    command = claude_command(clone)

    if clone:
        out(f"Клон architect-agent: {clone}")
        out("Этот путь попадёт только в пользовательские настройки хоста, не в репозиторий проекта.")
    else:
        out("Клон не найден (пакет установлен как библиотека): сервер запускается командой `architect` из PATH.")
        found = which("architect")
        out(f"architect → {found}" if found else "⚠️ команда architect не найдена в PATH: установите пакет (pip install architect-agent)")
    out("")
    out("Claude Code (пользовательский уровень, вне репозиториев):")
    out(f"  {shell_line(command)}")
    out("")
    out("Codex: добавьте в ~/.codex/config.toml (файл мы не меняем):")
    out("".join(f"  {line}\n" for line in codex_snippet(clone).splitlines()).rstrip("\n"))
    if not args.apply:
        out("")
        out("Ничего не изменено. Чтобы подключить Claude Code, выполните: architect setup --apply")
        return 0

    out("")
    if not which("claude"):
        out("❌ Команда claude не найдена в PATH: установите Claude Code или выполните команду выше на машине, где он есть.")
        return 1
    if run(["claude", "mcp", "get", SERVER_NAME], capture_output=True, text=True).returncode == 0:
        out(f"⏭ Сервер {SERVER_NAME} уже подключён к Claude Code: ничего не меняю.")
        out(f"  Чтобы подключить заново: claude mcp remove {SERVER_NAME} --scope user, затем снова architect setup --apply")
        return 0
    done = run(command, capture_output=True, text=True)
    if done.returncode != 0:
        out(f"❌ claude mcp add завершилась с ошибкой: {(done.stderr or done.stdout).strip()[:300]}")
        return 1
    out(f"✅ Сервер {SERVER_NAME} подключён к Claude Code (пользовательский уровень).")
    out("Дальше: откройте свой проект в Claude Code и вызовите /mcp__architect__init")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
