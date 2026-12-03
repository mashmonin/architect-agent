"""Предпросмотр маскирования: что именно уйдёт наружу (spec 002, сценарий 3).

Значения секретов не печатаются никогда; остальные можно скрыть флагом --no-values.
"""
import os
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from architect.core.gateway import CODE_SUFFIXES, find

# текст, где что-то может лежать: модель, документы, конфиги, скрипты и исходный код (секреты чаще всего именно там)
TEXT_SUFFIXES = ({".dsl", ".md", ".txt", ".yaml", ".yml", ".json", ".toml", ".ini", ".cfg", ".properties", ".xml", ".sh", ".env"}
                 | CODE_SUFFIXES)
MAX_FILE_BYTES = 1_000_000


@dataclass
class FileReport:
    path: Path
    dsl: bool
    masked: str
    occurrences: Counter = field(default_factory=Counter)  # вид -> сколько вхождений в файле


def _is_text(path):
    """По расширению; отдельно — файлы .env и .env.* (у них нет «настоящего» расширения)."""
    return path.suffix.lower() in TEXT_SUFFIXES or path.name == ".env" or path.name.startswith(".env.")


def collect_files(target, skip_dirs=frozenset(), skipped=None):
    """Один файл как есть; папка — все текстовые файлы внутри (по расширению и размеру).

    skip_dirs — имена каталогов внутри цели, в которые не заходить; пропущенные пути складываются в skipped.
    Сама цель не пропускается: если её указали явно, просматриваем.
    """
    target = Path(target)
    if target.is_file():
        return [target]
    if not target.is_dir():
        raise FileNotFoundError(f"Не найдено: {target}")
    found = []
    for folder, dirs, files in os.walk(target):
        folder = Path(folder)
        if skipped is not None:
            skipped.extend(str((folder / d).relative_to(target)) for d in dirs if d in skip_dirs)
        dirs[:] = [d for d in dirs if d not in skip_dirs]
        found.extend(p for p in (folder / name for name in files)
                     if p.is_file() and _is_text(p) and p.stat().st_size <= MAX_FILE_BYTES)
    return sorted(found)


def preview_file(masker, path):
    """Замаскировать файл так же, как это сделает агент: .dsl — в DSL-режиме."""
    path = Path(path)
    text = path.read_text(encoding="utf-8", errors="replace")
    dsl = path.suffix.lower() == ".dsl"
    occurrences = Counter(m.kind for m in find(text, masker.categories, masker.terms, dsl))
    return FileReport(path, dsl, masker.mask(text, dsl=dsl), occurrences)


def format_report(reports, masker, root=None, show_values=True, show_masked=False):
    """Текстовый отчёт. Значения секретов в нём невозможны: Masker.replacements() их не отдаёт."""
    lines = []
    for r in reports:
        name = r.path.relative_to(root) if root and r.path.is_relative_to(root) else r.path
        found = ", ".join(f"{kind} ×{n}" for kind, n in sorted(r.occurrences.items())) or "ничего не найдено"
        lines.append(f"== {name} [{'DSL' if r.dsl else 'текст'}]: {found}")
        if show_masked:
            lines += ["--- что уйдёт наружу:", r.masked, "---"]

    replacements = masker.replacements()
    lines.append("")
    if replacements:
        lines.append("Замены (одна заглушка на одно значение):")
        for placeholder, kind, value in replacements:
            shown = "(скрыто)" if value is None or not show_values else value
            lines.append(f"  {placeholder:<14} {kind:<7} {shown}")
    else:
        lines.append("Заменить нечего.")

    totals = Counter()
    for r in reports:
        totals.update(r.occurrences)
    lines.append("")
    lines.append("Итого вхождений: " + (", ".join(f"{k} ×{n}" for k, n in sorted(totals.items())) or "0"))
    lines.append("Это best-effort, не гарантия: значения вне шаблонов и словаря не находятся.")
    return "\n".join(lines)
