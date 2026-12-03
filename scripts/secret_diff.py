"""Сравнить находки SECRET двух версий детектора на одних и тех же файлах (spec 008).

    uv run python scripts/secret_diff.py ПАПКА [ПАПКА ...] [--base РЕВИЗИЯ] [--list]

Старая версия берётся из git (core/gateway.py на ревизии --base), новая — из рабочей копии.
Значения не печатаются и не сохраняются: только файл, строка и вид изменения.
"""
import argparse
import subprocess
import sys
import types
from pathlib import Path

from architect.core import gateway
from architect.core.preview import collect_files
from architect.core.scan import DEPENDENCY_DIRS

REPO = Path(__file__).resolve().parents[1]
BASE = "9de2896"  # состояние детектора до spec 008
SOURCE = "src/architect/core/gateway.py"


def load_detector(revision):
    source = subprocess.run(["git", "show", f"{revision}:{SOURCE}"], cwd=REPO, capture_output=True, text=True,
                            check=True).stdout
    module = types.ModuleType("gateway_base")
    sys.modules[module.__name__] = module  # этого требует dataclass
    exec(compile(source, f"{SOURCE}@{revision}", "exec"), module.__dict__)
    return module


def secrets(detector, path, text):
    """{номер строки: {(начало, конец)}} — только позиции, без значений."""
    found = {}
    for match in detector.find(text, {"secrets"}, dsl=path.suffix.lower() == ".dsl", code=detector.is_code_file(path)):
        found.setdefault(text.count("\n", 0, match.start) + 1, set()).add((match.start, match.end))
    return found


def compare(target, old, new=gateway):
    """(итоги, изменения): изменения — список (файл, строка, 'новая' | 'пропала' | 'другие границы')."""
    target = Path(target)
    files = collect_files(target, DEPENDENCY_DIRS)
    totals = {"files": len(files), "old_files": 0, "old": 0, "new_files": 0, "new": 0}
    changes = []
    for path in files:
        text = path.read_text(encoding="utf-8", errors="replace")
        before, after = secrets(old, path, text), secrets(new, path, text)
        for key, found in (("old", before), ("new", after)):
            totals[key] += sum(len(spans) for spans in found.values())
            totals[key + "_files"] += bool(found)
        name = str(path.relative_to(target)) if target.is_dir() else path.name
        for line in sorted(before.keys() | after.keys()):
            if line not in before:
                changes.append((name, line, "новая"))
            elif line not in after:
                changes.append((name, line, "пропала"))
            elif before[line] != after[line]:
                changes.append((name, line, "другие границы"))
    return totals, changes


def report(target, totals, changes, show_list):
    lines = [f"== {Path(target).resolve().name}: файлов {totals['files']}",
             f"   было:  файлов с SECRET {totals['old_files']}, находок {totals['old']}",
             f"   стало: файлов с SECRET {totals['new_files']}, находок {totals['new']}",
             f"   изменённых строк: {len(changes)}"]
    if show_list:
        lines += [f"   {kind:<15} {name}:{line}" for name, line, kind in changes]
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Сравнить находки SECRET до и после изменения детектора; значения не печатаются.")
    parser.add_argument("targets", nargs="+", help="папки или файлы")
    parser.add_argument("--base", default=BASE, help=f"ревизия со старым детектором (по умолчанию {BASE})")
    parser.add_argument("--list", action="store_true", help="перечислить изменённые строки")
    args = parser.parse_args(argv)
    old = load_detector(args.base)
    for target in args.targets:
        print(report(target, *compare(target, old), args.list))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
