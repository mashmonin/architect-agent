"""Конфигурация автономного режима: модели, адрес API, маршруты (конституция п.1: модель — данные).

Общие секции masking и mcp читает core (architect.core.config).
"""
from dataclasses import dataclass, field
from pathlib import Path

from architect.core.config import DEFAULT_CONFIG, ConfigError, McpConfig, MaskingConfig, parse_masking, parse_mcp, read_config_file
from architect.core.prompts import COMMANDS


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
    masking: MaskingConfig = field(default_factory=MaskingConfig)
    mcp: McpConfig | None = None  # нет секции — MCP не используется


def load_config(path=DEFAULT_CONFIG) -> Config:
    path = Path(path)
    data = read_config_file(path)
    if not data.get("default_model"):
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
        masking=parse_masking(data.get("masking"), path),
        mcp=parse_mcp(data.get("mcp")),
    )
