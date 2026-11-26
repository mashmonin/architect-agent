"""Чтение architect.yaml и промптов команд (конституция п.1 и п.2: модель и промпты — данные)."""
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from architect.gateway import ALL_CATEGORIES

ROOT = Path(__file__).resolve().parents[2]  # корень репозитория
DEFAULT_CONFIG = ROOT / "architect.yaml"
PROMPTS_DIR = ROOT / "prompts"
COMMANDS = ("validate", "analyze", "requirements", "increment")


class ConfigError(Exception):
    """Понятная ошибка конфигурации."""


@dataclass
class Route:
    model: str
    fallback: list = field(default_factory=list)


@dataclass
class MaskingConfig:
    """Настройки маскирования (spec 002). По умолчанию маскируем всё."""
    categories: frozenset = ALL_CATEGORIES
    terms_file: Path = ROOT / "masking.local.yaml"


@dataclass
class Config:
    default_model: str
    api_base: str | None = None
    max_steps: int = 10
    routes: dict = field(default_factory=dict)  # команда -> Route
    masking: MaskingConfig = field(default_factory=MaskingConfig)


def load_config(path=DEFAULT_CONFIG) -> Config:
    path = Path(path)
    if not path.is_file():
        raise ConfigError(f"Конфиг не найден: {path}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        raise ConfigError(f"Не удалось разобрать {path}: {e}") from e
    if not isinstance(data, dict) or not data.get("default_model"):
        raise ConfigError(f"В {path} обязателен ключ default_model")

    routes = {}
    for command, rule in (data.get("routes") or {}).items():
        if command not in COMMANDS:
            raise ConfigError(f"Неизвестная команда в routes: {command!r} (есть: {', '.join(COMMANDS)})")
        if not isinstance(rule, dict) or not rule.get("model"):
            raise ConfigError(f"У правила routes.{command} обязателен ключ model")
        routes[command] = Route(rule["model"], list(rule.get("fallback") or []))

    return Config(
        default_model=data["default_model"],
        api_base=data.get("api_base"),
        max_steps=int(data.get("max_steps", 10)),
        routes=routes,
        masking=_load_masking(data.get("masking"), path),
    )


def _load_masking(section, config_path: Path) -> MaskingConfig:
    """Секция masking. Ошибки не прощаем: опечатка не должна тихо ослабить защиту."""
    result = MaskingConfig(terms_file=config_path.parent / "masking.local.yaml")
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
        result.terms_file = (config_path.parent / Path(terms_file).expanduser()).resolve()  # абсолютный путь остаётся как есть
    return result


def load_prompt(command: str, prompts_dir=PROMPTS_DIR) -> str:
    """Текст промпта команды из prompts/<команда>.md."""
    if command not in COMMANDS:
        raise ConfigError(f"Неизвестная команда {command!r} (есть: {', '.join(COMMANDS)})")
    path = Path(prompts_dir) / f"{command}.md"
    if not path.is_file():
        raise ConfigError(f"Промпт не найден: {path}")
    return path.read_text(encoding="utf-8")
