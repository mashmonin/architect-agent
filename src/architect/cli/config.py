"""Конфигурация автономного режима: модели, настройки на уровне модели, маршруты (конституция п.1: модель — данные).

Общие секции masking и mcp читает core (architect.core.config). Ключи в конфиг не попадают: только имя
переменной окружения (api_key_env), ADR 0013.
"""
import re
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path

from architect.core.config import (ConfigError, McpConfig, MaskingConfig, config_base_dir, default_config_path,
                                   parse_masking, parse_mcp, read_config_file)
from architect.core.prompts import AGENT_COMMANDS

PROXY_PREFIX = "gigachat-proxy/"  # модели корпоративного прокси (ADR 0004)
_ENV_NAME = re.compile(r"[A-Z_][A-Z0-9_]{0,63}")
_MODEL_KEYS = {"api_base", "ca_bundle", "api_key_env", "timeout"}


@dataclass
class Route:
    model: str
    fallback: list = field(default_factory=list)


@dataclass(frozen=True)
class ModelSettings:
    api_base: str | None = None
    ca_bundle: Path | None = None        # цепочка сертификатов; только для gigachat-proxy/
    api_key_env: str | None = None       # ИМЯ переменной окружения с ключом, не сам ключ
    timeout: int | None = None


@dataclass
class Config:
    default_model: str
    max_steps: int = 10
    routes: dict = field(default_factory=dict)  # команда -> Route
    models: list = field(default_factory=list)  # [(имя или шаблон, ModelSettings)] в порядке файла
    masking: MaskingConfig = field(default_factory=MaskingConfig)
    mcp: McpConfig | None = None  # нет секции — MCP не используется

    def settings_for(self, model: str) -> ModelSettings:
        """Точное имя главнее шаблонов; среди шаблонов выигрывает первый в файле."""
        for pattern, settings in self.models:
            if pattern == model:
                return settings
        for pattern, settings in self.models:
            if fnmatchcase(model, pattern):
                return settings
        return ModelSettings()


def load_config(path=None) -> Config:
    path = Path(path) if path else default_config_path()
    data = read_config_file(path)
    if "api_base" in data:
        raise ConfigError('api_base больше не задаётся на верхнем уровне: перенесите его в models, например '
                          'models."gigachat-proxy/*".api_base (ADR 0013)')
    if not data.get("default_model"):
        raise ConfigError(f"В {path} обязателен ключ default_model")

    routes = {}
    for command, rule in (data.get("routes") or {}).items():
        if command not in AGENT_COMMANDS:
            raise ConfigError(f"Неизвестная команда в routes: {command!r} (есть: {', '.join(AGENT_COMMANDS)})")
        if not isinstance(rule, dict) or not rule.get("model"):
            raise ConfigError(f"У правила routes.{command} обязателен ключ model")
        routes[command] = Route(rule["model"], list(rule.get("fallback") or []))

    config = Config(
        default_model=data["default_model"],
        max_steps=int(data.get("max_steps", 10)),
        routes=routes,
        models=_parse_models(data.get("models"), config_base_dir(path)),
        masking=parse_masking(data.get("masking"), config_base_dir(path)),
        mcp=parse_mcp(data.get("mcp")),
    )
    _check_proxy_models_have_an_address(config)
    return config


def _parse_models(section, base_dir: Path) -> list:
    if section is None:
        return []
    if not isinstance(section, dict):
        raise ConfigError("models должен быть словарём «имя или шаблон модели: настройки»")
    result = []
    for pattern, body in section.items():
        where = f"models.{pattern}"
        if not isinstance(body, dict):
            raise ConfigError(f"{where} должен быть словарём настроек")
        unknown = set(body) - _MODEL_KEYS
        if unknown:
            raise ConfigError(f"{where}: неизвестные ключи {', '.join(sorted(map(str, unknown)))} "
                              f"(допустимо: {', '.join(sorted(_MODEL_KEYS))})")
        result.append((str(pattern), _parse_model_settings(str(pattern), body, base_dir)))
    return result


def _parse_model_settings(pattern: str, body: dict, base_dir: Path) -> ModelSettings:
    where = f"models.{pattern}"
    api_base = body.get("api_base")
    if api_base is not None and not (isinstance(api_base, str) and re.match(r"https?://\S+$", api_base)):
        raise ConfigError(f"{where}.api_base должен быть адресом http:// или https://")

    api_key_env = body.get("api_key_env")
    if api_key_env is not None:
        valid = isinstance(api_key_env, str) and _ENV_NAME.fullmatch(api_key_env)
        looks_like_a_key = valid and "_" not in api_key_env and len(api_key_env) >= 20   # AKIA…, длинные «имена» без «_»
        if not valid or looks_like_a_key:   # значение в сообщение не включаем
            raise ConfigError(f"{where}.api_key_env: здесь нужно имя переменной окружения "
                              "(например, OPENROUTER_API_KEY), а не сам ключ: ключи в конфиг не кладём")

    timeout = body.get("timeout")
    if timeout is not None and (not isinstance(timeout, int) or isinstance(timeout, bool) or timeout <= 0):
        raise ConfigError(f"{where}.timeout должен быть положительным числом секунд")

    ca_bundle = body.get("ca_bundle")
    if ca_bundle is not None:
        if not pattern.startswith(PROXY_PREFIX):
            raise ConfigError(f"{where}.ca_bundle поддерживается только для моделей {PROXY_PREFIX}*")
        if not isinstance(ca_bundle, str) or not ca_bundle.strip():
            raise ConfigError(f"{where}.ca_bundle должен быть путём к файлу")
        resolved = (base_dir / Path(ca_bundle).expanduser()).resolve()
        if not resolved.is_file():
            raise ConfigError(f"{where}.ca_bundle: файл не найден: {resolved}")
        ca_bundle = resolved
    return ModelSettings(api_base, ca_bundle, api_key_env, timeout)


def _check_proxy_models_have_an_address(config: Config):
    names = [config.default_model]
    for route in config.routes.values():
        names += [route.model, *route.fallback]
    for name in dict.fromkeys(names):
        if name.startswith(PROXY_PREFIX) and not config.settings_for(name).api_base:
            raise ConfigError(f'Для модели {name} не задан адрес: добавьте models."{PROXY_PREFIX}*".api_base')
