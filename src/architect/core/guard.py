"""Хук-сторож для Claude Code: не даёт прочитать файл с секретами (spec 003, ADR 0011).

Подключается как PreToolUse-хук на инструмент Read. Протокол (документация Claude Code): JSON со stdin
(tool_name, tool_input.file_path, cwd); код выхода 2 блокирует вызов, текст из stderr видит модель.
Хук ничего не подменяет и не меняет — только отказывает, поэтому файлы проекта не портятся.

Это второй рубеж, а не гарантия: хук не видит файлы, добавленные через @-ссылки, чтение через Bash и Grep,
а файлы больше MAX_SCAN_BYTES проверяются только по началу.
"""
import argparse
import json
import os
import sys
from pathlib import Path

from architect.core.config import ConfigError, load_project_config
from architect.core.gateway import find, is_code_file

EXIT_ALLOW, EXIT_BLOCK = 0, 2
MAX_SCAN_BYTES = 2_000_000
MAX_LINES_SHOWN = 10


def _block(message):
    print(f"architect guard: {message}", file=sys.stderr)
    return EXIT_BLOCK


def main(argv=None, stdin=None) -> int:
    parser = argparse.ArgumentParser(
        prog="architect guard",
        description="PreToolUse-хук для Claude Code: блокирует чтение файлов с секретами. Вход — JSON хука на stdin.",
        epilog="Коды выхода: 0 — можно читать, 2 — чтение заблокировано (по документации хоста).")
    parser.add_argument("--config", default=None, help="architect.yaml (секция masking); иначе конфиг проекта из поля cwd хука")
    args = parser.parse_args(argv)

    try:
        event = json.loads((stdin or sys.stdin).read())
        if not isinstance(event, dict):
            raise ValueError
    except ValueError:
        return _block("не удалось разобрать вход хука; проверить файл нельзя, поэтому чтение заблокировано")

    if event.get("tool_name") != "Read":
        return EXIT_ALLOW
    file_path = (event.get("tool_input") or {}).get("file_path")
    if not file_path:
        return EXIT_ALLOW
    cwd = Path(event.get("cwd") or os.getcwd())

    try:
        config = load_project_config(cwd, args.config)
    except ConfigError as e:
        return _block(f"не удалось прочитать конфиг ({e}); чтение заблокировано, исправьте настройки masking")
    if "secrets" not in config.masking.categories:
        return EXIT_ALLOW  # пользователь явно отказался от защиты секретов

    path = Path(file_path)
    path = path if path.is_absolute() else cwd / path
    try:
        if not path.is_file():
            return EXIT_ALLOW
        with open(path, "rb") as f:
            chunk = f.read(MAX_SCAN_BYTES)
    except OSError:
        return EXIT_ALLOW  # прочитать не получится и у самого хоста
    if b"\0" in chunk:
        return EXIT_ALLOW  # бинарный файл

    text = chunk.decode("utf-8", errors="replace")
    lines = sorted({text.count("\n", 0, m.start) + 1 for m in find(text, {"secrets"}, code=is_code_file(path))})
    if not lines:
        return EXIT_ALLOW
    shown = ", ".join(str(n) for n in lines[:MAX_LINES_SHOWN]) + (" …" if len(lines) > MAX_LINES_SHOWN else "")
    return _block(f"чтение {path.name} заблокировано: в файле найдены секреты (строки: {shown}). Значения не показываются. "
                  "Уберите секреты из файла или передайте нужное иначе; где что лежит, покажет `architect scan`.")
