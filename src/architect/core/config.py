"""Общая часть конфигурации: секции masking и mcp (читают и CLI, и MCP-сервер, ADR 0011).

default_model, api_base и routes — только автономный режим, см. architect.cli.config.
"""
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from architect.core.gateway import ALL_CATEGORIES

PACKAGE_DIR = Path(__file__).resolve().parents[1]  # папка пакета architect: данные лежат рядом с кодом (ADR 0015)
DEFAULT_CONFIG = PACKAGE_DIR / "defaults" / "architect.yaml"  # встроенный конфиг: единственный источник правды


def default_config_path() -> Path:
    """Конфиг по умолчанию: ARCHITECT_CONFIG → ./architect.yaml в текущей папке → встроенный (ADR 0014, 0015)."""
    explicit = os.environ.get("ARCHITECT_CONFIG")
    if explicit:
        return Path(explicit).expanduser()
    local = Path.cwd() / "architect.yaml"
    return local if local.is_file() else DEFAULT_CONFIG


def config_base_dir(path) -> Path:
    """От какой папки считаются относительные пути конфига: от его собственной; у встроенного — от текущей."""
    path = Path(path)
    return Path.cwd() if path.resolve() == DEFAULT_CONFIG.resolve() else path.parent


class ConfigError(Exception):
    """Понятная ошибка конфигурации."""


@dataclass
class MaskingConfig:
    """Настройки маскирования (spec 002). По умолчанию маскируем всё."""
    categories: frozenset = ALL_CATEGORIES
    terms_file: Path = field(default_factory=lambda: Path.cwd() / "masking.local.yaml")


@dataclass
class McpConfig:
    """Как запускать MCP-сервер Structurizr (ADR 0007). `-y` — чтобы npx не ждал вопроса об установке."""
    command: str = "npx"
    args: list = field(default_factory=lambda: ["-y", "mcp-remote", "https://mcp.structurizr.com/mcp"])
    timeout: int = 60


@dataclass
class CoreConfig:
    masking: MaskingConfig = field(default_factory=MaskingConfig)
    mcp: McpConfig | None = None  # нет секции — MCP Structurizr не используется


LOCAL_NAME = "architect.local.yaml"  # машинный слой рядом с архитектурным конфигом, в .gitignore (spec 011, ADR 0023)
_WINDOWS_DRIVE = re.compile(r"^[A-Za-z]:[\\/]")


def is_machine_path(value) -> bool:
    """Значение привязано к машине: абсолютный путь, домашняя папка (`~`, /Users/, /home/) или диск Windows.

    Обычное имя команды (`npx`) и относительный путь переносимы.
    """
    if not isinstance(value, str):
        return False
    return (value.startswith(("/", "~", "\\\\")) or bool(_WINDOWS_DRIVE.match(value))
            or "/Users/" in value or "/home/" in value)


def machine_values(data, prefix="") -> list:
    """[(ключ через точку, значение)] для всех строк со машинными путями в разобранном конфиге; в списках ключ — индекс."""
    if isinstance(data, dict):
        items = data.items()
    elif isinstance(data, list):
        items = enumerate(data)
    else:
        return [(prefix, data)] if is_machine_path(data) else []
    found = []
    for key, value in items:
        found += machine_values(value, f"{prefix}.{key}" if prefix else str(key))
    return found


def deep_merge(base: dict, override: dict) -> dict:
    """Новый словарь: значения из override главнее; вложенные словари сливаются по ключам, остальное заменяется."""
    result = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def local_config_path(path) -> Path:
    """Где лежит машинный слой для конфига `path`: рядом с ним; у встроенного конфига — в текущей папке."""
    path = Path(path)
    folder = Path.cwd() if path.resolve() == DEFAULT_CONFIG.resolve() else path.parent
    return folder / LOCAL_NAME


def read_single_file(path) -> dict:
    """Прочитать один yaml-файл как словарь (пустой файл — пустой словарь), без слоёв."""
    path = Path(path)
    if not path.is_file():
        raise ConfigError(f"Конфиг не найден: {path}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        raise ConfigError(f"Не удалось разобрать {path}: {e}") from e
    if not isinstance(data, dict):
        raise ConfigError(f"Конфиг {path} должен быть словарём «ключ: значение»")
    return data


def read_config_file(path) -> dict:
    """Конфиг как словарь: переносимый файл, поверх него `architect.local.yaml`, если он есть."""
    data = read_single_file(path)
    local = local_config_path(path)
    if local.is_file() and local.resolve() != Path(path).resolve():
        data = deep_merge(data, read_single_file(local))
    return data


def load_core_config(path=None, base_dir=None) -> CoreConfig:
    """Только общие секции; остальные ключи (default_model, routes, ...) игнорируются.

    base_dir — от какой папки считать относительные пути; по умолчанию см. config_base_dir.
    """
    path = Path(path) if path else default_config_path()
    data = read_config_file(path)
    base = Path(base_dir) if base_dir else config_base_dir(path)
    return CoreConfig(masking=parse_masking(data.get("masking"), base), mcp=parse_mcp(data.get("mcp")))


def load_project_config(project: Path, explicit=None) -> CoreConfig:
    """Конфиг: --config → <проект>/architect.yaml → общий architect.yaml (если есть) → значения по умолчанию."""
    if explicit:
        return load_core_config(explicit)
    for candidate in (project / "architect.yaml", default_config_path()):
        if candidate.is_file():
            # встроенный конфиг не лежит рядом с проектом: словарь ищем в корне проекта, а не в текущей папке
            return load_core_config(candidate, base_dir=project if candidate.resolve() == DEFAULT_CONFIG.resolve() else None)
    return CoreConfig(masking=MaskingConfig(terms_file=project / "masking.local.yaml"))


def parse_masking(section, base_dir: Path) -> MaskingConfig:
    """Секция masking. Ошибки не прощаем: опечатка не должна тихо ослабить защиту.

    base_dir — папка, от которой считаются относительные пути (обычно папка конфига).
    """
    result = MaskingConfig(terms_file=base_dir / "masking.local.yaml")
    if section is None:
        return result  # секции нет — маскируем всё
    if not isinstance(section, dict):
        raise ConfigError("masking должен быть словарём (categories, terms_file)")
    unknown = set(section) - {"categories", "terms_file"}
    if unknown:
        raise ConfigError(f"Неизвестные ключи в masking: {', '.join(sorted(map(str, unknown)))} "
                          "(допустимо: categories, terms_file)")

    categories = section.get("categories")
    if categories is not None:  # null — как «не задано»: остаются все категории
        if not isinstance(categories, list) or not all(isinstance(c, str) for c in categories):
            raise ConfigError("masking.categories должен быть списком строк")
        bad = [c for c in categories if c not in ALL_CATEGORIES]
        if bad:
            raise ConfigError(f"Неизвестные категории в masking.categories: {', '.join(bad)} "
                              f"(допустимо: {', '.join(sorted(ALL_CATEGORIES))})")
        result.categories = frozenset(categories)  # пустой список = явно ничего не маскировать

    terms_file = section.get("terms_file")
    if terms_file is not None:
        if not isinstance(terms_file, str) or not terms_file.strip():
            raise ConfigError("masking.terms_file должен быть путём к файлу")
        result.terms_file = (base_dir / Path(terms_file).expanduser()).resolve()  # абсолютный путь остаётся как есть
    return result


def parse_mcp(section) -> McpConfig | None:
    if section is None:
        return None
    if not isinstance(section, dict) or set(section) - {"structurizr"}:
        raise ConfigError("mcp: допустим только ключ structurizr (command, args, timeout)")
    body = section.get("structurizr") or {}
    if not isinstance(body, dict) or set(body) - {"command", "args", "timeout"}:
        raise ConfigError("mcp.structurizr: допустимы только ключи command, args, timeout")
    result = McpConfig()
    if "command" in body:
        if not isinstance(body["command"], str) or not body["command"].strip():
            raise ConfigError("mcp.structurizr.command должен быть непустой строкой")
        result.command = body["command"]
    if "args" in body:
        if not isinstance(body["args"], list) or not all(isinstance(a, str) for a in body["args"]):
            raise ConfigError("mcp.structurizr.args должен быть списком строк")
        result.args = list(body["args"])
    if "timeout" in body:
        if not isinstance(body["timeout"], int) or isinstance(body["timeout"], bool) or body["timeout"] <= 0:
            raise ConfigError("mcp.structurizr.timeout должен быть положительным числом секунд")
        result.timeout = body["timeout"]
    return result
