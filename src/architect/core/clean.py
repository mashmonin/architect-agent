"""Что в `structurizr/` создано агентом (spec 010, ADR 0022). Только чтение: удаляет хост после подтверждения."""
import hashlib
import os
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path

from architect.core.tools import Tool, ToolError, ToolResult

ARCH_DIR = "structurizr"
MARKER = "// architect: discover"  # первая строка каждого .dsl, созданного discover

MARKED, UNMARKED, KEPT = "создан агентом", "без метки", "остаётся"

SAME = "копия в git совпадает"
DIFFERS = "в git другая версия — изменения пропадут"
UNTRACKED = "нет в git — не вернуть"
NO_GIT = "git недоступен — считайте, что не вернуть"

MAX_KEPT_SHOWN = 20  # удаляемые файлы перечисляются все, остающиеся — сокращённо
GIT_TIMEOUT = 30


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


def git_states(project, paths) -> dict[str, str]:
    """Можно ли вернуть каждый файл из git.

    `git status` не вызывается: он запускает фильтры и мониторы из настроек чужого репозитория (ADR 0022).
    Берётся только список файлов индекса, содержимое сравнивается здесь.
    """
    index = _git_index(Path(project))
    if index is None:
        return {path: NO_GIT for path in paths}
    states = {}
    for path in paths:
        if path not in index:
            states[path] = UNTRACKED
            continue
        states[path] = SAME if _blob_matches(Path(project) / path, index[path]) else DIFFERS
    return states


def _git_index(project):
    """Путь (относительно проекта) → идентификаторы содержимого в индексе; None, если git ответить не смог."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}  # чужие GIT_DIR увели бы в другой репозиторий
    env["GIT_OPTIONAL_LOCKS"] = "0"
    command = ["git", "-c", "core.fsmonitor=false", "-C", str(project), "ls-files", "-s", "-z", "--", ARCH_DIR]
    try:
        done = subprocess.run(command, capture_output=True, env=env, timeout=GIT_TIMEOUT, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    index = {}
    for record in done.stdout.split(b"\0"):
        info, tab, name = record.partition(b"\t")
        fields = info.split()
        if tab and len(fields) == 3:  # режим, идентификатор, стадия (при конфликте записей несколько)
            index.setdefault(os.fsdecode(name), set()).add(fields[1].decode("ascii", "replace"))
    return index


def _blob_matches(path, ids):
    if len(ids) != 1:  # неразрешённый конфликт слияния
        return False
    expected = next(iter(ids))
    try:
        data = path.read_bytes()
    except OSError:
        return False
    algorithm = hashlib.sha256 if len(expected) == 64 else hashlib.sha1
    return algorithm(b"blob %d\0" % len(data) + data).hexdigest() == expected


def report(project) -> str:
    """Текст для человека: что будет удалено, что требует отдельного согласия, что останется. Без содержимого файлов."""
    items = find_files(project)
    if not (Path(project) / ARCH_DIR).exists():
        return f"Папки {ARCH_DIR}/ нет — удалять нечего."
    # имя с непечатаемым символом нельзя ни показать точно, ни надёжно передать в команду удаления
    odd = [item for item in items if not item.path.isprintable()]
    marked = [item.path for item in items if item.group == MARKED and item not in odd]
    unmarked = [item.path for item in items if item.group == UNMARKED and item not in odd]
    kept = [item.path for item in items if item.group == KEPT and item not in odd]
    states = git_states(project, marked + unmarked)

    lines = []
    if not marked and not unmarked:
        lines.append(f"В {ARCH_DIR}/ нет файлов агента — удалять нечего.")
    for title, paths in ((f"Созданы агентом — удаляются после подтверждения ({len(marked)}):", marked),
                         (f"Без метки (созданы раньше или вручную) — только по отдельному подтверждению ({len(unmarked)}):",
                          unmarked)):
        if paths:
            lines += ["", title, *(f"  {path} — {states[path]}" for path in paths)]
    if kept:
        lines += ["", f"Остаются ({len(kept)}):", *(f"  {path}" for path in kept[:MAX_KEPT_SHOWN])]
        if len(kept) > MAX_KEPT_SHOWN:
            lines.append(f"  … и ещё {len(kept) - MAX_KEPT_SHOWN}")
    if odd:
        lines += ["", f"Не удаляются: в имени есть непечатаемые символы ({len(odd)}), проверьте вручную:",
                  *("  " + "".join(c if c.isprintable() else "?" for c in item.path) for item in odd)]

    first = _emptied(project, set(marked))
    if first:
        lines += ["", "Опустеют после удаления созданных агентом (убирать в этом порядке):", *(f"  {d}/" for d in first)]
    second = [d for d in _emptied(project, set(marked + unmarked)) if d not in first]
    if second:
        lines += ["", "Опустеют, только если удалить и файлы без метки:", *(f"  {d}/" for d in second)]

    if f"{ARCH_DIR}/workspace.json" in marked + unmarked:
        lines += ["", "⚠️ В workspace.json может лежать расстановка элементов, сделанная мышью в просмотрщике: она пропадёт."]
    return "\n".join(lines).strip("\n")


def _emptied(project, removed) -> list[str]:
    """Папки, в которых после удаления `removed` ничего не останется; сначала самые вложенные."""
    folders = set()
    for path in removed:
        parts = path.split("/")[:-1]
        folders.update("/".join(parts[:n]) for n in range(1, len(parts) + 1))
    gone, emptied = set(removed), []
    for folder in sorted(folders, key=lambda f: (-f.count("/"), f)):
        try:
            names = os.listdir(Path(project) / folder)
        except OSError:
            continue
        if all(f"{folder}/{name}" in gone for name in names):
            gone.add(folder)
            emptied.append(folder)
    return emptied


# ---- инструмент MCP-сервера ----

def _run_clean_list(project, args, masker):
    try:
        return ToolResult(report(project))
    except CleanError as e:
        raise ToolError(f"{e}. Список не составлен: ничего не удаляй") from None


CLEAN_LIST = Tool(
    spec={
        "type": "function",
        "function": {
            "name": "clean_list",
            "description": "Показать, что в папке structurizr/ в корне проекта создано агентом: файлы с меткой, без метки "
                           "и остающиеся, и можно ли вернуть каждый из git. Только читает: ничего не удаляет и не изменяет, "
                           "содержимое файлов не выводит, наружу ничего не отправляет. Удаляй только после подтверждения "
                           "пользователя и только перечисленные здесь файлы; без метки — по отдельному подтверждению.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    run=_run_clean_list,
)

