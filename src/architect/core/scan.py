"""Сторож: где в файлах лежат чувствительные данные — без самих значений (spec 003, ADR 0011).

Вывод `scan` попадает и в терминал, и в контекст LLM (как MCP-инструмент), поэтому значений в нём нет
никогда: только файл, строка и вид находки. Это best-effort, не гарантия.
"""
import argparse
import os
import stat
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from architect.core.config import ConfigError, CoreConfig, default_config_path, load_core_config
from architect.core.gateway import ALL_CATEGORIES, Masker, MaskingError, build_masker, find, is_code_file
from architect.core.tools import Tool, ToolError, ToolResult
from architect.core.preview import MAX_FILE_BYTES

EXIT_CLEAN, EXIT_FOUND, EXIT_ERROR = 0, 1, 2
# чужой и собранный код, служебные кэши: засоряют отчёт; по умолчанию не просматриваются (spec 008, 009)
DEPENDENCY_DIRS = frozenset({"node_modules", ".git", ".venv", "venv", "vendor", "target", "build", "dist", ".gradle",
                             "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"})
# исход для каждого файла (spec 009): прочитан или пропущен с причиной
READ, BINARY, TOO_BIG, OUTSIDE_LINK, UNREADABLE = "прочитан", "двоичный", "слишком большой", "ссылка наружу", "не прочитан"
# lock-файлы пишет менеджер пакетов: в них сотни адресов реестров, поэтому там ищутся только секреты (spec 009)
LOCK_NAMES = frozenset({"package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml"})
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
    files: list = field(default_factory=list)        # [(путь, исход)] — всё, что встретилось, кроме пропущенных каталогов
    not_checked: list = field(default_factory=list)  # что сканирование НЕ проверяло — «чисто» без этого вводит в заблуждение
    skipped_dirs: list = field(default_factory=list)

    @property
    def has_secrets(self):
        return any(f.kind == "SECRET" for f in self.findings)


def scan_target(target, masker, root=None, include_deps=False) -> ScanReport:
    """Просканировать файл или папку: все текстовые файлы, независимо от расширения.

    root — корень проекта: цель обязана лежать внутри (для MCP-сервера).
    include_deps — заходить и в каталоги зависимостей, сборки и кэшей (DEPENDENCY_DIRS).
    """
    target = Path(target)
    if root is not None:
        root = Path(root).resolve()
        target = (root / target).resolve()  # абсолютный путь вне root тоже окажется вне
        if not target.is_relative_to(root):
            raise ScanError(f"путь вне директории проекта: {target.name}")
    if not target.exists():
        raise ScanError(f"не найден: {target.name}")
    base = target if target.is_dir() else target.parent

    findings, files, skipped = [], [], []
    for path, outcome, text in _walk(target, frozenset() if include_deps else DEPENDENCY_DIRS, skipped):
        rel = str(path.relative_to(base)) if path.is_relative_to(base) else path.name
        files.append((rel, outcome))
        if outcome != READ:
            continue
        dsl = path.suffix.lower() == ".dsl"
        categories, terms = masker.categories, masker.terms
        if is_lock_file(path):
            categories, terms = categories & {"secrets"}, None
        for match in find(text, categories, terms, dsl, code=is_code_file(path)):
            findings.append(Finding(rel, text.count("\n", 0, match.start) + 1, match.kind))
    findings.sort(key=lambda f: (f.path, f.line, f.kind))
    read = sum(outcome == READ for _, outcome in files)
    files.sort()
    skipped = sorted(str(p.relative_to(base)) for p in skipped)
    return ScanReport(read, findings, files, _not_checked(masker, files, skipped), skipped)


def is_lock_file(path) -> bool:
    name = Path(path).name.lower()
    return name in LOCK_NAMES or name.endswith(".lock")


def _walk(target, skip_dirs, skipped):
    """(путь, исход, текст или None) для всего внутри цели. Пропущенные по имени каталоги складываются в skipped.

    Названное целью явно читается, даже если это ссылка или каталог из skip_dirs.
    """
    if not target.is_dir():
        yield (target, *_read(target))
        return
    inside = target.resolve()
    errors = []  # каталоги, в которые не пустили: os.walk иначе молчит о них
    for folder, dirs, names in os.walk(target, onerror=errors.append):
        folder = Path(folder)
        skipped.extend(folder / d for d in dirs if d in skip_dirs)
        dirs[:] = sorted(d for d in dirs if d not in skip_dirs)
        for path in (folder / d for d in dirs):
            # по ссылкам на каталоги не ходим: внутреннее и так будет просмотрено, а внешнее надо назвать
            if path.is_symlink() and not path.resolve().is_relative_to(inside):
                yield path, OUTSIDE_LINK, None
        for path in (folder / name for name in sorted(names)):
            if path.is_symlink() and not path.resolve().is_relative_to(inside):
                yield path, OUTSIDE_LINK, None
            else:
                yield (path, *_read(path))
    for error in errors:
        yield Path(error.filename), UNREADABLE, None


def _read(path):
    """(исход, текст или None)."""
    try:
        info = path.stat()
        if not stat.S_ISREG(info.st_mode):
            return UNREADABLE, None  # именованный канал и подобное: чтение могло бы зависнуть
        if info.st_size > MAX_FILE_BYTES:
            return TOO_BIG, None
        data = path.read_bytes()
    except OSError:
        return UNREADABLE, None
    if b"\0" in data:
        return BINARY, None
    return READ, data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")


def _printable(path):
    """Имя файла не должно дорисовывать строки отчёта: его читают человек и модель."""
    return "".join(ch if ch.isprintable() else "?" for ch in path)


def _some(paths):
    shown = ", ".join(_printable(p) for p in paths[:MAX_SKIPPED_SHOWN])
    return shown + (f" и ещё {len(paths) - MAX_SKIPPED_SHOWN}" if len(paths) > MAX_SKIPPED_SHOWN else "")


def _not_checked(masker, files=(), skipped=()):
    notes = []
    if skipped:
        notes.append(f"каталоги зависимостей, сборки и кэшей: {_some(skipped)} "
                     "(просмотреть: --include-deps или указать каталог целью)")
    binary = sum(outcome == BINARY for _, outcome in files)
    if binary:
        notes.append(f"двоичные файлы: {binary}")
    for wanted, title in ((TOO_BIG, f"слишком большие (больше {MAX_FILE_BYTES // 1_000_000} МБ)"),
                          (OUTSIDE_LINK, "ссылки, ведущие за пределы цели"), (UNREADABLE, "не удалось прочитать")):
        paths = [path for path, outcome in files if outcome == wanted]
        if paths:
            notes.append(f"{title}: {len(paths)} — {_some(paths)}")
    locks = [path for path, outcome in files if outcome == READ and is_lock_file(path)]
    if locks:
        notes.append(f"lock-файлы, где искались только секреты: {len(locks)} — {_some(locks)}")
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
            lines.append(_printable(path))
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


def format_files(report: ScanReport) -> str:
    """Полный список: что стало с каждым файлом. Только названия."""
    rows = [(path, "только секреты" if outcome == READ and is_lock_file(path) else outcome) for path, outcome in report.files]
    rows += [(folder + "/", "каталог пропущен") for folder in report.skipped_dirs]
    return "\n".join(["Файлы:"] + [f"  {outcome:<16}  {_printable(path)}" for path, outcome in sorted(rows)])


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
                           "Используй перед чтением файлов проекта, чтобы не подключать секреты к агенту. Читаются все "
                           "текстовые файлы; каталоги зависимостей, сборки и кэшей пропускаются, пока не указаны целью. «Чисто» — не "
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
                        help="просматривать и каталоги зависимостей, сборки и кэшей (node_modules, build, dist и подобные)")
    parser.add_argument("--list-files", action="store_true",
                        help="после отчёта перечислить все файлы: прочитан или пропущен и почему")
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
    if args.list_files:
        print("\n" + format_files(report))
    return EXIT_FOUND if report.has_secrets or (args.strict and report.findings) else EXIT_CLEAN
