"""Склейка !include в один текст Structurizr DSL (ADR 0007).

Удалённый MCP-сервер не читает файлы, поэтому включения разворачиваем сами — только внутри
директории проекта. Для каждой строки результата запоминаем, из какого файла она пришла.
"""
import re
from dataclasses import dataclass
from pathlib import Path

# !include "файл" | !include файл, с необязательным // комментарием в конце; закомментированные строки не совпадают
_INCLUDE = re.compile(r'^[ \t]*!include[ \t]+(?:"([^"\n]+)"|(\S+))[ \t]*(?://.*)?$')
_LINE_REF = re.compile(r"\bline (\d+)\b")
MAX_DEPTH = 10


class DslError(Exception):
    """Не удалось собрать DSL. Текст ошибки покажем модели, чтобы она могла исправиться."""


@dataclass
class FlatDsl:
    text: str
    origins: list  # для каждой строки text: (файл относительно проекта, номер строки в нём)

    def annotate(self, answer: str) -> str:
        """Ответ сервера как есть + расшифровка номеров строк (сервер считает их в склеенном тексте)."""
        numbers = sorted({int(n) for n in _LINE_REF.findall(answer) if 1 <= int(n) <= len(self.origins)})
        if not numbers:
            return answer
        lines = [f"  {n} → {self.origins[n - 1][0]}:{self.origins[n - 1][1]}" for n in numbers]
        return (answer.rstrip("\n") + "\n\n[Номера строк в ответе относятся к склеенному тексту; "
                "соответствие файлам проекта:]\n" + "\n".join(lines))


def flatten(project, path) -> FlatDsl:
    """Прочитать .dsl и развернуть все !include (файлы внутри проекта)."""
    root = Path(project).resolve()
    lines, origins = [], []
    _load(root, _resolve(root, root, path), [], lines, origins)
    return FlatDsl("\n".join(lines) + "\n", origins)


def _resolve(root: Path, base: Path, name: str) -> Path:
    target = (base / name).resolve()  # resolve убирает '..' и раскрывает симлинки
    if not target.is_relative_to(root):
        raise DslError(f"путь {name!r} вне директории проекта")
    if target.is_dir():
        raise DslError(f"{name!r} — каталог; !include каталогов не поддерживается")
    if not target.is_file():
        raise DslError(f"файл {name!r} не найден")
    if target.suffix.lower() != ".dsl":
        raise DslError(f"{name!r}: поддерживаются только файлы .dsl")
    return target


def _load(root, file: Path, stack, lines, origins):
    if file in stack:
        raise DslError("циклический !include: " + " → ".join(str(p.relative_to(root)) for p in [*stack, file]))
    if len(stack) >= MAX_DEPTH:
        raise DslError(f"!include вложен глубже {MAX_DEPTH} уровней")
    rel = str(file.relative_to(root))
    for number, line in enumerate(file.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        match = _INCLUDE.match(line)
        if not match:
            lines.append(line)
            origins.append((rel, number))
            continue
        name = match.group(1) or match.group(2)
        if "://" in name:
            raise DslError(f"{name!r}: удалённые !include не поддерживаются (файлы с сети не загружаем)")
        _load(root, _resolve(root, file.parent, name), [*stack, file], lines, origins)
