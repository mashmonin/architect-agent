"""Чтение architect.yaml и промптов команд (конституция п.1 и п.2: модель и промпты — данные)."""
from dataclasses import dataclass, field
from pathlib import Path

import yaml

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
class Config:
    default_model: str
    api_base: str | None = None
    max_steps: int = 10
    routes: dict = field(default_factory=dict)  # команда -> Route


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
    )


def load_prompt(command: str, prompts_dir=PROMPTS_DIR) -> str:
    """Текст промпта команды из prompts/<команда>.md."""
    if command not in COMMANDS:
        raise ConfigError(f"Неизвестная команда {command!r} (есть: {', '.join(COMMANDS)})")
    path = Path(prompts_dir) / f"{command}.md"
    if not path.is_file():
        raise ConfigError(f"Промпт не найден: {path}")
    return path.read_text(encoding="utf-8")
