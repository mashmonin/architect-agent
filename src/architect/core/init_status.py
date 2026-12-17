"""Состояние шагов первичной настройки проекта (spec 012, ADR 0024). Только чтение.

Код считает, что готово, а что нет; файлы меняет хост по сценарию `prompts/init.md` после согласия пользователя.
Не путать с `core/init.py`: тот — команда `architect init`, создающая architect.yaml.
Модуль не читает код проекта и значения секретов и ничего не запускает.
"""
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from architect.core.config import (DEFAULT_CONFIG, LOCAL_NAME, ConfigError, load_project_config, local_config_path,
                                   machine_values, read_single_file)
from architect.core.gateway import MaskingError, load_terms
from architect.core.hosting import find_clone, hook_settings
from architect.core.tools import Tool, ToolError, ToolResult

OK, TODO, PROBLEM, NA = "ok", "todo", "problem", "n/a"
ICONS = {OK: "✅", TODO: "⏭", PROBLEM: "⚠️", NA: "➖"}
MIN_PYTHON = (3, 10)
TOOLS = (("uv", True, "запускает сервер и команды проекта"),
         ("git", True, "нужен `clean` и проверка, что можно вернуть из git"),
         ("npx", True, "нужен `validate` и `inspect` (через mcp-remote)"))


@dataclass(frozen=True)
class Step:
    key: str                                  # имя шага для аргумента `/init <шаг>`
    title: str
    status: str                               # ok | todo | problem | n/a
    facts: list = field(default_factory=list)  # что найдено: пути, файлы
    action: str = ""                          # что делать дальше, если не ok
    command: str = ""                         # точная команда или правка, если она есть


def in_gitignore(project, name) -> bool:
    """Есть ли в `.gitignore` проекта строка ровно с этим именем (`name` или `/name`); сложные шаблоны не разбираем."""
    ignore = Path(project) / ".gitignore"
    if not ignore.is_file():
        return False
    lines = (line.strip() for line in ignore.read_text(encoding="utf-8", errors="replace").splitlines())
    return any(line in (name, "/" + name) for line in lines)


def find_config(project, environ):
    """(путь к конфигу, откуда он): ARCHITECT_CONFIG → <проект>/architect.yaml → встроенный."""
    explicit = environ.get("ARCHITECT_CONFIG")
    if explicit:
        return Path(explicit).expanduser(), "ARCHITECT_CONFIG"
    own = Path(project) / "architect.yaml"
    if own.is_file():
        return own, "architect.yaml проекта"
    return DEFAULT_CONFIG, "встроенный"


def check_environment(project, *, which, environ, python, **_) -> Step:
    facts, problems = [], []
    version = ".".join(map(str, python[:3]))
    facts.append(f"Python {version}")
    if tuple(python[:2]) < MIN_PYTHON:
        problems.append(f"Python {version} старше {'.'.join(map(str, MIN_PYTHON))}: обновите Python")
    for name, _required, why in TOOLS:
        found = which(name)
        facts.append(f"{name} → {found}" if found else f"{name}: не найден ({why})")
        if not found:
            problems.append(f"не найден {name}: установите его; если он установлен, но не в PATH, "
                            f"путь укажите в {LOCAL_NAME}, а не в переносимых файлах")
    config, source = find_config(project, environ)
    layers = source
    try:
        read_single_file(config)
        local = local_config_path(config) if config.resolve() != DEFAULT_CONFIG.resolve() else Path(project) / LOCAL_NAME
        if local.is_file():
            read_single_file(local)
            layers += f" + {LOCAL_NAME}"
    except ConfigError as e:
        problems.append(str(e))
    facts.append(f"конфиг: {config if source != 'встроенный' else 'встроенный'} ({layers})")
    if problems:
        return Step("environment", "Окружение", PROBLEM, facts, "; ".join(problems))
    return Step("environment", "Окружение", OK, facts)


def check_portability(project, *, environ, **_) -> Step:
    config, source = find_config(project, environ)
    local = Path(project) / LOCAL_NAME if config.resolve() == DEFAULT_CONFIG.resolve() else local_config_path(config)
    facts = []
    if config.resolve() == DEFAULT_CONFIG.resolve():
        facts.append("своего architect.yaml в проекте нет: используется встроенный, машинных путей в нём нет")
        found = []
    else:
        try:
            found = machine_values(read_single_file(config))
        except ConfigError as e:
            return Step("portability", "Переносимость", PROBLEM, [f"конфиг: {config}"], str(e))
        facts.append(f"проверен {config}")
    if local.is_file():
        facts.append(f"{LOCAL_NAME}: есть ({local})")
        if not in_gitignore(project, LOCAL_NAME):
            return Step("portability", "Переносимость", PROBLEM, facts,
                        f"{LOCAL_NAME} не указан в .gitignore проекта: машинные пути могут попасть в git",
                        f"добавить строку `{LOCAL_NAME}` в .gitignore")
    if found:
        facts += [f"машинный путь: {key} = {value}" for key, value in found]
        return Step("portability", "Переносимость", PROBLEM, facts,
                    f"перенесите эти значения из {config.name} в {LOCAL_NAME} (он в .gitignore), "
                    "а в переносимом файле оставьте имя команды",
                    "; ".join(f"{key}: {value}" for key, value in found))
    return Step("portability", "Переносимость", OK, facts)


SETTINGS = ".claude/settings.json"                # общий файл проекта: попадает в git
SETTINGS_LOCAL = ".claude/settings.local.json"    # личный файл: Claude Code не отправляет его в git


def _guard_hooks(settings):
    """Хуки-сторожа в разобранных настройках Claude Code: PreToolUse на Read, команда которого — `architect guard`."""
    found = []
    for entry in (settings.get("hooks") or {}).get("PreToolUse") or []:
        if not isinstance(entry, dict) or "Read" not in str(entry.get("matcher", "")):
            continue
        for hook in entry.get("hooks") or []:
            if not isinstance(hook, dict):
                continue
            parts = [str(hook.get("command", "")), *map(str, hook.get("args") or [])]
            tokens = " ".join(parts).split()  # команда может быть и одной строкой: "architect guard"
            if "guard" in tokens and any(t == "architect" or t.endswith("/architect") for t in tokens):
                found.append(parts)
    return found


def _installed_command(which):
    """`architect` как самостоятельная команда в PATH хоста. Путь внутри окружения Python не считается:
    `uv run` и venv добавляют его в PATH только процессу сервера, а хук запускает сам Claude Code."""
    found = which("architect")
    if not found:
        return None
    try:
        if Path(found).absolute().is_relative_to(Path(sys.prefix).absolute()):
            return None
    except ValueError:
        pass
    clone = find_clone()
    if clone and Path(found).absolute().is_relative_to(clone / ".venv"):
        return None
    return found


def check_guard(project, *, which, **_) -> Step:
    title, facts, hooked = "Хук-сторож guard", [], []
    for name in (SETTINGS, SETTINGS_LOCAL):
        path = Path(project) / name
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("не словарь")
        except ValueError as e:
            return Step("guard", title, PROBLEM, [f"{name}: не разобрать ({e})"],
                        f"исправьте {name} вручную: файл не JSON-объект; мы его не перезаписываем")
        for parts in _guard_hooks(data):
            hooked.append((name, parts))
    if hooked:
        facts += [f"хук найден в {name}: {' '.join(parts)}" for name, parts in hooked]
        shared = [(n, p) for n, p in hooked if n == SETTINGS and any(machine_values(p))]
        if shared and not any(n == SETTINGS_LOCAL for n, _ in hooked):
            return Step("guard", title, PROBLEM, facts,
                        f"в {SETTINGS} (он в git) хук с машинным путём: перенесите его в {SETTINGS_LOCAL}, "
                        "а из общего файла уберите",
                        json.dumps(hook_settings(find_clone()), ensure_ascii=False, indent=2))
        return Step("guard", title, OK, facts)
    installed = _installed_command(which)
    clone = None if installed else find_clone()
    if not installed and not clone:
        return Step("guard", title, PROBLEM, ["хука нет; команда architect не найдена и клон не определён"],
                    "установите пакет (команда `architect` в PATH) или запустите init из клона")
    target = SETTINGS if installed else SETTINGS_LOCAL
    facts.append("хука нет")
    facts.append(f"architect как команда: {installed}" if installed else
                 f"architect не установлен как команда: хук запускается из клона, путь к нему — только в {SETTINGS_LOCAL}")
    facts.append(f"{target}: {'уже есть, объедините хук с его содержимым, не перезаписывая' if (Path(project) / target).is_file() else 'нет, будет создан'}")
    return Step("guard", title, TODO, facts,
                f"добавить хук в {target}: он блокирует чтение файлов с секретами",
                json.dumps(hook_settings(None if installed else clone), ensure_ascii=False, indent=2))


VIEWER_DIR = ("examples", "viewer")   # папка просмотрщика в клоне (spec 004)
OVERRIDE = "docker-compose.override.yml"
VOLUME_TARGET = "/usr/local/structurizr/"
_VOLUME_NUMBER = re.compile(re.escape(VOLUME_TARGET) + r"(\d+)-")


def _slug(name) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "project"


def check_docker(project, *, which, run, **_) -> Step:
    title = "Просмотрщик диаграмм"
    later = "когда будет Docker: /mcp__architect__init docker"
    docker = which("docker")
    if not docker:
        return Step("docker", title, NA, ["docker не найден: шаг необязательный"],
                    f"пропустить; установите Docker и вернитесь ({later})")
    try:
        done = run([docker, "compose", "version"], capture_output=True, text=True, timeout=15)
        compose_ok = done.returncode == 0
    except (OSError, subprocess.SubprocessError):
        compose_ok = False
    facts = [f"docker → {docker}"]
    if not compose_ok:
        return Step("docker", title, NA, facts + ["`docker compose` недоступен"],
                    f"пропустить; установите плагин Docker Compose и вернитесь ({later})")
    facts.append("docker compose: доступен")
    structurizr = Path(project).resolve() / "structurizr"
    if not structurizr.is_dir():
        return Step("docker", title, NA, facts + ["в проекте нет structurizr/: показывать пока нечего"],
                    "сначала создайте модель: /mcp__architect__discover, затем /mcp__architect__init docker")
    clone = find_clone()
    if not clone:
        return Step("docker", title, TODO, facts + ["папка просмотрщика (examples/viewer) недоступна: сервер установлен не из клона"],
                    "добавьте проект в docker-compose.override.yml просмотрщика вручную (spec 004)")
    viewer = clone.joinpath(*VIEWER_DIR)
    override = viewer / OVERRIDE
    text = override.read_text(encoding="utf-8", errors="replace") if override.is_file() else ""
    facts.append(f"{override}: {'есть' if text else 'нет'} (он в .gitignore клона, пути в нём личные)")
    if str(structurizr) in text:
        return Step("docker", title, OK, facts + [f"проект уже подключён: {structurizr}"])
    numbers = [int(n) for n in _VOLUME_NUMBER.findall(text)]
    number = max(numbers, default=1) + 1  # 1 занят демонстрационным проектом из docker-compose.yml
    line = f"- {structurizr}:{VOLUME_TARGET}{number}-{_slug(Path(project).resolve().name)}"
    if text:
        action = f"добавить строку в services.structurizr.volumes файла {override}, затем запустить контейнер"
        command = f"{line}\n(запуск: cd {viewer} && docker compose up -d; открыть http://localhost:8083/workspace/{number}/diagrams)"
    else:
        action = f"создать {override} с этим содержимым, затем запустить контейнер"
        command = (f"services:\n  structurizr:\n    volumes:\n      {line}\n"
                   f"(запуск: cd {viewer} && docker compose up -d; открыть http://localhost:8083/workspace/{number}/diagrams)")
    return Step("docker", title, TODO, facts + [f"проект {structurizr} не подключён"], action, command)


DICTIONARY = "masking.local.yaml"
DICTIONARY_TEMPLATE = (
    "# Словарь маскирования: названия систем, компаний и ФИО, которые нельзя отправлять наружу.\n"
    "# Файл в .gitignore, в git не попадает. Совпадение — целое слово без учёта регистра, склонения перечисляйте отдельно.\n"
    "# Слово короче 3 символов — ошибка. Вписывайте только действительно чувствительное.\n"
    "# Образец с примерами: masking.local.example.yaml в клоне architect-agent.\n"
    "names: []     # например: - НазваниеКомпании\n"
    "people: []    # например: - Иванов Иван Иванович\n")


def check_dictionary(project, *, environ, **_) -> Step:
    title = "Словарь маскирования"
    try:
        cfg = load_project_config(Path(project), explicit=environ.get("ARCHITECT_CONFIG"))
    except ConfigError as e:
        return Step("dictionary", title, PROBLEM, [], f"конфиг не читается: {e}")
    terms_file = Path(cfg.masking.terms_file)
    facts = [f"файл словаря: {terms_file}"]
    if "names" not in cfg.masking.categories:
        return Step("dictionary", title, NA, facts + ["категория names отключена в конфиге: словарь не используется"],
                    "ничего не нужно")
    ignored = in_gitignore(project, terms_file.name) if terms_file.parent == Path(project) else None
    if not terms_file.is_file():
        facts.append("файла нет: названия систем, компаний и ФИО маскироваться не будут")
        return Step("dictionary", title, TODO, facts,
                    "создать файл-образец и (по желанию) впишите названия сами: проект я не просматриваю и названий не придумываю; "
                    f"добавить `{terms_file.name}` в .gitignore, если его там нет",
                    f"создать {terms_file} с содержимым:\n{DICTIONARY_TEMPLATE}")
    try:
        terms = load_terms(terms_file)
    except MaskingError as e:
        return Step("dictionary", title, PROBLEM, facts, f"файл словаря содержит ошибку: {e}")
    facts.append(f"записей: {terms!r}")  # только количество
    if ignored is False:
        return Step("dictionary", title, PROBLEM, facts,
                    f"{terms_file.name} не указан в .gitignore: названия могут попасть в git",
                    f"добавить строку `{terms_file.name}` в .gitignore")
    if terms.is_empty:
        return Step("dictionary", title, TODO, facts,
                    "файл пуст: впишите названия и ФИО (names, people); пока они не маскируются")
    return Step("dictionary", title, OK, facts)


CHECKS = {"environment": check_environment, "portability": check_portability, "guard": check_guard,
          "docker": check_docker, "dictionary": check_dictionary}  # порядок = номера шагов
STEP_KEYS = tuple(CHECKS)


def collect(project, only=None, *, which=shutil.which, environ=None, python=None, run=subprocess.run) -> list:
    """Состояние шагов (все или один по ключу). Неизвестный ключ — ConfigError с перечнем допустимых."""
    if only is not None and only not in CHECKS:
        raise ConfigError(f"Неизвестный шаг «{only}». Допустимо: {', '.join(CHECKS)}")
    deps = dict(which=which, environ=os.environ if environ is None else environ, python=python or sys.version_info, run=run)
    return [check(Path(project), **deps) for key, check in CHECKS.items() if only in (None, key)]


def format_status(steps) -> str:
    lines = []
    for number, step in enumerate(steps, 1):
        lines.append(f"Шаг «{step.key}» — {step.title}: {ICONS[step.status]} {step.status}")
        lines += [f"  - {fact}" for fact in step.facts]
        if step.action:
            lines.append(f"  Что делать: {step.action}")
        if step.command:
            lines.append(f"  Команда/правка: {step.command}")
        lines.append("")
    return "\n".join(lines).rstrip()


# ---- инструмент MCP-сервера ----

def _run_init_status(project, args, masker):
    step = args.get("step") or None
    try:
        return ToolResult(format_status(collect(project, step)))
    except ConfigError as e:
        raise ToolError(str(e)) from None


INIT_STATUS = Tool(
    spec={
        "type": "function",
        "function": {
            "name": "init_status",
            "description": "Показать состояние шагов первичной настройки проекта: окружение, переносимость конфига, хук-сторож, "
                           "просмотрщик диаграмм, словарь маскирования; у каждого шага статус, найденные пути и что делать. "
                           "Только читает: ничего не меняет и не запускает, содержимое кода и значения секретов не читает, "
                           "наружу ничего не отправляет. Меняй файлы только после показа команд и согласия пользователя.",
            "parameters": {"type": "object", "properties": {
                "step": {"type": "string", "description": f"один шаг ({', '.join(CHECKS)}); без него — все шаги"}}},
        },
    },
    run=_run_init_status,
)
