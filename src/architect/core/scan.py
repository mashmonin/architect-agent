"""Сторож: где в файлах лежат чувствительные данные — без самих значений (spec 003, ADR 0011).

Вывод `scan` попадает и в терминал, и в контекст LLM (как MCP-инструмент), поэтому значений в нём нет
никогда: только файл, строка и вид находки. Это best-effort, не гарантия.
"""
import argparse
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from architect.core.config import ConfigError, CoreConfig, default_config_path, load_core_config
from architect.core.gateway import ALL_CATEGORIES, Masker, MaskingError, build_masker, find, is_code_file
from architect.core.tools import Tool, ToolError, ToolResult
from architect.core.preview import collect_files

EXIT_CLEAN, EXIT_FOUND, EXIT_ERROR = 0, 1, 2
# чужой и собранный код: засоряет отчёт; по умолчанию не просматривается (spec 008, ADR 0020)
DEPENDENCY_DIRS = frozenset({"node_modules", ".git", ".venv", "venv", "vendor", "target", "build", "dist", ".gradle",
                             "__pycache__"})
MAX_SKIPPED_SHOWN = 10


class ScanError(Exception):
    """Нельзя просканировать цель (нет такого пути, путь вне проекта)."""


@dataclass(frozen=True)
class Finding:
    path: str   # относительно сканируемой папки
    line: int
    kind: str   # SECRET, EMAIL, PHONE, IP, URL, HOST, NAME, PERSON — само значение не хранится


@dataclass
class ScanReport:
    files_scanned: int = 0
    findings: list = field(default_factory=list)
    not_checked: list = field(default_factory=list)  # что сканирование НЕ проверяло — «чисто» без этого вводит в заблуждение

    @property
    def has_secrets(self):
        return any(f.kind == "SECRET" for f in self.findings)


def scan_target(target, masker, root=None, include_deps=False) -> ScanReport:
    """Просканировать файл или папку. root — корень проекта: цель обязана лежать внутри (для MCP-сервера).

    include_deps — заходить и в каталоги зависимостей и сборки (DEPENDENCY_DIRS).
    """
    target = Path(target)
    if root is not None:
        root = Path(root).resolve()
        target = (root / target).resolve()  # абсолютный путь вне root тоже окажется вне
        if not target.is_relative_to(root):
            raise ScanError(f"путь вне директории проекта: {target.name}")
    skipped = []
    try:
        files = collect_files(target, frozenset() if include_deps else DEPENDENCY_DIRS, skipped)
    except FileNotFoundError:
        raise ScanError(f"не найден: {target.name}") from None
    base = target if target.is_dir() else target.parent

    findings = []
    for path in files:
        text = path.read_text(encoding="utf-8", errors="replace")
        dsl = path.suffix.lower() == ".dsl"
        rel = str(path.relative_to(base)) if path.is_relative_to(base) else path.name
        for match in find(text, masker.categories, masker.terms, dsl, code=is_code_file(path)):
            findings.append(Finding(rel, text.count("\n", 0, match.start) + 1, match.kind))
    findings.sort(key=lambda f: (f.path, f.line, f.kind))
    return ScanReport(len(files), findings, _not_checked(masker, sorted(skipped)))


def _not_checked(masker, skipped=()):
    notes = []
    if skipped:
        shown = ", ".join(skipped[:MAX_SKIPPED_SHOWN])
        if len(skipped) > MAX_SKIPPED_SHOWN:
            shown += f" и ещё {len(skipped) - MAX_SKIPPED_SHOWN}"
        notes.append(f"каталоги зависимостей и сборки: {shown} (просмотреть: --include-deps или указать каталог целью)")
    off = sorted(ALL_CATEGORIES - masker.categories)
    if off:
        notes.append("категории, отключённые в конфиге: " + ", ".join(off))
    dictionary_empty = masker.terms is None or masker.terms.is_empty
    if dictionary_empty and masker.categories & {"names", "personal"}:
        notes.append("названия систем, компаний и ФИО — словарь пуст или не найден (masking.local.yaml)")
    return notes


def format_report(report: ScanReport, strict=False) -> str:
    """Текстовый отчёт. Значений в нём нет по построению: Finding их не хранит."""
    lines = [f"Просмотрено файлов: {report.files_scanned}"]
    if not report.findings:
        lines.append("Чувствительных данных не найдено.")
    else:
        by_file = {}
        for f in report.findings:
            by_file.setdefault(f.path, {}).setdefault(f.kind, []).append(f.line)
        lines.append(f"Найдено вхождений: {len(report.findings)} (файлов: {len(by_file)})")
        for path, kinds in by_file.items():
            lines.append("")
            lines.append(path)
            for kind, numbers in sorted(kinds.items()):
                shown = ", ".join(str(n) for n in sorted(set(numbers)))
                lines.append(f"  {kind:<7} ×{len(numbers)}  строки: {shown}")
        totals = Counter(f.kind for f in report.findings)
        lines += ["", "Итого: " + ", ".join(f"{k} ×{n}" for k, n in sorted(totals.items()))]
        if report.has_secrets:
            lines.append("⚠️ Найдены секреты: уберите их, прежде чем подключать эти файлы к агенту.")
        elif strict:
            lines.append("⚠️ Режим --strict: любые находки считаются ошибкой.")
    if report.not_checked:
        lines += ["", "Не проверялись:"] + [f"  - {note}" for note in report.not_checked]
    lines += ["", "Это best-effort, не гарантия: значения вне шаблонов и словаря не находятся."]
    return "\n".join(lines)


def _run_scan_tool(project, args, masker):
    try:
        report = scan_target(args.get("path") or ".", masker or Masker(), root=project)
    except ScanError as e:
        raise ToolError(str(e)) from None
    return ToolResult(format_report(report))


SCAN = Tool(
    spec={
        "type": "function",
        "function": {
            "name": "scan",
            "description": "Найти чувствительные данные (секреты, email, телефоны, IP, URL, названия и ФИО из словаря) "
                           "в файлах проекта. Возвращает только файл, строку и вид находки, сами значения не показывает. "
                           "Используй перед чтением файлов проекта, чтобы не подключать секреты к агенту. Каталоги "
                           "зависимостей и сборки пропускаются, пока не указаны целью. «Чисто» — не "
                           "гарантия: в конце отчёта перечислено, что не проверялись (например, словарь пуст).",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "description": "файл или папка внутри проекта; по умолчанию весь проект"}},
            },
        },
    },
    run=_run_scan_tool,
)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="architect scan",
        description="Найти чувствительные данные в файлах проекта; значения в отчёте не печатаются.",
        epilog="Коды выхода: 0 — чисто (или только не-секреты), 1 — найдены секреты (с --strict — любые находки), 2 — ошибка.")
    parser.add_argument("target", help="файл или папка")
    parser.add_argument("--config", default=None, help="architect.yaml (секция masking); по умолчанию — общий конфиг, если он есть")
    parser.add_argument("--strict", action="store_true", help="считать ошибкой любые находки, а не только секреты")
    parser.add_argument("--include-deps", action="store_true",
                        help="просматривать и каталоги зависимостей и сборки (node_modules, build, dist и подобные)")
    args = parser.parse_args(argv)
    try:
        default = default_config_path()
        cfg_path = Path(args.config) if args.config else (default if default.is_file() else None)
        masking = (load_core_config(cfg_path) if cfg_path else CoreConfig()).masking
        masker = build_masker(masking.categories, masking.terms_file, notify=lambda t: print(t, file=sys.stderr))
        report = scan_target(Path(args.target).expanduser(), masker, include_deps=args.include_deps)
    except (ConfigError, MaskingError, ScanError) as e:
        print(f"Ошибка: {e}", file=sys.stderr)
        return EXIT_ERROR
    print(format_report(report, args.strict))
    return EXIT_FOUND if report.has_secrets or (args.strict and report.findings) else EXIT_CLEAN
