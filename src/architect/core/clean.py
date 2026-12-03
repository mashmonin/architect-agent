"""Что в `structurizr/` создано агентом (spec 010, ADR 0022). Только чтение: удаляет хост после подтверждения."""
import os
import stat
from dataclasses import dataclass
from pathlib import Path

ARCH_DIR = "structurizr"
MARKER = "// architect: discover"  # первая строка каждого .dsl, созданного discover

MARKED, UNMARKED, KEPT = "создан агентом", "без метки", "остаётся"


class CleanError(Exception):
    """Список составить нельзя: лучше отказать, чем перечислить не то."""


@dataclass(frozen=True)
class Item:
    path: str    # относительно корня проекта, через «/»
    group: str   # MARKED, UNMARKED или KEPT


def find_files(project) -> list[Item]:
    """Все файлы и ссылки внутри `structurizr/` с группой каждого, по алфавиту. Нет папки — пустой список."""
    root = Path(project) / ARCH_DIR
    if root.is_symlink():
        raise CleanError(f"{ARCH_DIR} — символическая ссылка: по ней не ходим")
    if not root.exists():
        return []
    if not root.is_dir():
        raise CleanError(f"{ARCH_DIR} — не папка")
    files = dict(_walk(root))  # части пути внутри structurizr/ → обычный ли это файл
    groups = {parts: _group(root.joinpath(*parts), parts) if regular else KEPT for parts, regular in files.items()}
    # служебные файлы просмотрщика идут за моделью: без помеченного workspace.dsl — только отдельное подтверждение
    viewer_group = MARKED if groups.get(("workspace.dsl",)) == MARKED else UNMARKED
    for parts, regular in files.items():
        if regular and _is_viewer_file(parts):
            groups[parts] = viewer_group
    return [Item("/".join((ARCH_DIR, *parts)), groups[parts]) for parts in sorted(groups)]


def _walk(root):
    """(части пути, обычный ли файл) для всего, что не является настоящей папкой. По ссылкам не ходим."""
    def fail(error):
        raise CleanError(f"не удалось прочитать папку внутри {ARCH_DIR}: {error.strerror}")

    for folder, subfolders, names in os.walk(root, onerror=fail):
        links = [name for name in subfolders if os.path.islink(os.path.join(folder, name))]
        for name in names + links:
            path = Path(folder, name)
            try:
                regular = stat.S_ISREG(path.lstat().st_mode)
            except OSError:
                regular = False
            yield path.relative_to(root).parts, regular


def _is_model_file(parts):
    if parts in (("workspace.dsl",), ("styles.dsl",)):
        return True
    return len(parts) == 3 and parts[0] == "domains" and parts[2] in ("model.dsl", "view.dsl")


def _is_viewer_file(parts):
    return parts == ("workspace.json",) or (len(parts) > 1 and parts[0] == ".structurizr")


def _group(path, parts):
    if not _is_model_file(parts):
        return KEPT
    try:
        with open(path, "rb") as f:
            first = f.readline(200)
    except OSError:
        return KEPT  # не прочитали — не знаем, чей файл
    return MARKED if first.removeprefix(b"\xef\xbb\xbf").rstrip() == MARKER.encode() else UNMARKED
