"""`architect doctor`: проверка настройки и подключения без отправки данных проекта (spec 003, C2).

По умолчанию — только чтение: для прокси запрашивается список моделей, для облачных провайдеров проверяется
наличие ключа, для локальных серверов — что порт открыт. Реальный мини-запрос к модели (фиксированный текст
PING) — только по --ping. Значения ключей нигде не печатаются, только имена переменных.
"""
import shutil
import socket
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import httpx

from architect.cli import llm
from architect.cli.config import PROXY_PREFIX, load_config
from architect.cli.env import load_env
from architect.cli.router import call_kwargs
from architect.core.config import (ConfigError, DEFAULT_CONFIG, LOCAL_NAME, config_base_dir, local_config_path,
                                   machine_values, read_single_file)
from architect.core.gateway import MaskingError, build_masker
from architect.core.mcp_client import McpSession
from architect.core.prompts import COMMANDS, load_prompt

PING = "Ответь одним словом: pong"
ICONS = {"ok": "✅", "warn": "⚠️", "fail": "❌"}
KEY_HINT = "Задайте её в окружении или в файле .env (образец — .env.example)."


@dataclass(frozen=True)
class Check:
    status: str  # ok | warn | fail
    title: str
    detail: str = ""
    hint: str = ""


def _tcp_check(host, port):
    try:
        with socket.create_connection((host, port), timeout=3):
            return True
    except OSError:
        return False


def _open_remote(mcp_config):
    with McpSession(mcp_config.command, mcp_config.args, timeout=mcp_config.timeout) as session:
        return session.tool_names


def _models_with_roles(cfg):
    """[(модель, роль)] без повторов, в порядке: по умолчанию, маршруты, запасные."""
    seen, result = set(), []

    def add(model, role):
        if model not in seen:
            seen.add(model)
            result.append((model, role))
    add(cfg.default_model, "по умолчанию")
    for command, route in cfg.routes.items():
        add(route.model, f"маршрут {command}")
        for fallback in route.fallback:
            add(fallback, f"запасная для {command}")
    return result


def run_doctor(cfg, *, config_path=None, environ=None, ping=False, remote=False, env_loaded=(), env_files=(),
               http_get=httpx.get, tcp_check=_tcp_check, chat=llm.chat, which=shutil.which, open_remote=_open_remote):
    import os
    environ = os.environ if environ is None else environ
    result = []
    if config_path:
        result.append(_check_config(config_path))
    result.append(_check_env(env_loaded, env_files))
    for model, role in _models_with_roles(cfg):
        result.append(_check_model(cfg, model, role, role == "по умолчанию", environ, ping, http_get, tcp_check, chat))
    result.append(_check_masking(cfg))
    result.append(_check_mcp(cfg, which, remote, open_remote))
    result.append(_check_prompts())
    return result


def _check_config(config_path):
    """Какой конфиг найден, есть ли машинный слой и нет ли машинных путей в переносимом файле (spec 011)."""
    path = Path(config_path)
    local = local_config_path(path)
    layers = f"{path} + {LOCAL_NAME}" if local.is_file() and local.resolve() != path.resolve() else str(path)
    if path.resolve() == DEFAULT_CONFIG.resolve():
        return Check("ok", "Конфиг", f"{layers} (встроенный)")
    try:
        machine = machine_values(read_single_file(path))
    except ConfigError:
        return Check("ok", "Конфиг", layers)  # ошибки разбора показывает загрузка конфига
    if not machine:
        return Check("ok", "Конфиг", layers)
    keys = ", ".join(key for key, _ in machine)
    return Check("warn", "Конфиг", f"{layers}; машинные пути в переносимом файле: {keys}",
                 f"Перенесите эти значения в {local} (он в .gitignore): архитектурный конфиг должен работать на любой машине")


def _check_env(env_loaded, env_files):
    if not env_files:
        return Check("ok", ".env", "файлов .env нет: ключи берутся из окружения")
    existing = [Path(f) for f in env_files if Path(f).is_file()]
    if not existing:
        return Check("ok", ".env", "файла .env нет: ключи берутся из окружения")
    names = ", ".join(env_loaded) if env_loaded else "новых переменных нет"
    return Check("ok", ".env", f"найдено файлов: {len(existing)}; загружено переменных: {len(list(env_loaded))} ({names})")


def _check_model(cfg, model, role, critical, environ, ping, http_get, tcp_check, chat):
    title = f"Модель {model} ({role})"
    bad = "fail" if critical else "warn"
    settings = cfg.settings_for(model)
    if model.startswith(PROXY_PREFIX):
        problem, note = _probe_proxy(model, settings, http_get)
    else:
        problem, note = _probe_provider(model, settings, environ, tcp_check)
    if problem:
        detail, hint = problem
        return Check(bad, title, detail, hint)
    if ping:
        try:
            chat(model, [{"role": "user", "content": PING}], **call_kwargs(model, settings, environ))
            note += "; тестовый запрос выполнен"
        except llm.LLMError as e:
            return Check(bad, title, f"тестовый запрос не удался: {str(e).splitlines()[0][:200]}",
                         "Проверьте ключ, адрес и квоту провайдера")
    return Check("ok", title, note)


def _probe_proxy(model, settings, http_get):
    """Только GET /models: данные проекта и сообщения не отправляются."""
    url = settings.api_base.rstrip("/") + "/models"
    try:
        response = http_get(url, timeout=10, verify=str(settings.ca_bundle) if settings.ca_bundle else True)
    except Exception as e:
        text = str(e)
        if "CERTIFICATE" in text.upper() or "SSL" in text.upper():
            return (f"ошибка TLS при обращении к {settings.api_base}",
                    "Для корпоративного стенда укажите models.\"gigachat-proxy/*\".ca_bundle (цепочка сертификатов)"), ""
        return (f"прокси {settings.api_base} недоступен ({type(e).__name__})",
                "Запущен ли контейнер (docker ps)? Для корпоративного стенда нужен VPN"), ""
    if response.status_code != 200:
        return (f"прокси ответил HTTP {response.status_code}", "Проверьте адрес api_base и состояние прокси"), ""
    try:
        available = [m["id"] for m in response.json()["data"]]
    except Exception:
        return ("ответ прокси не похож на список моделей", "Проверьте, что api_base указывает на /api/v1"), ""
    name = model[len(PROXY_PREFIX):]
    if name not in available:
        shown = ", ".join(available[:6]) + (" …" if len(available) > 6 else "")
        return (f"модели {name} нет в списке прокси", f"Доступны: {shown}"), ""
    return None, f"прокси {settings.api_base} отвечает, модель в списке"


def _probe_provider(model, settings, environ, tcp_check):
    notes = []
    if settings.api_key_env:
        if not environ.get(settings.api_key_env):
            return (f"не задана переменная окружения {settings.api_key_env}", KEY_HINT), ""
        notes.append(f"ключ: переменная {settings.api_key_env} задана")
    elif not settings.api_base:
        missing = llm._missing_key_message(model)
        if missing:
            return (missing, KEY_HINT), ""
        notes.append("ключ найден или не требуется")
    if settings.api_base:
        parsed = urlparse(settings.api_base)
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        if not tcp_check(parsed.hostname, port):
            return (f"нет соединения с {parsed.hostname}:{port}", "Запущен ли сервер (для Ollama: ollama serve)?"), ""
        notes.append(f"{parsed.hostname}:{port} доступен")
    return None, "; ".join(notes) or "настроена"


def _check_masking(cfg):
    notes = []
    try:
        masker = build_masker(cfg.masking.categories, cfg.masking.terms_file, notify=notes.append)
    except MaskingError as e:
        return Check("fail", "Маскирование", str(e), "Исправьте файл словаря (masking.local.yaml)")
    detail = f"категории: {', '.join(sorted(cfg.masking.categories)) or 'нет'}; словарь: {masker.terms}"
    if notes:
        return Check("warn", "Маскирование", notes[0].lstrip("⚠️ ").strip(),
                     "Создайте masking.local.yaml по образцу masking.local.example.yaml")
    return Check("ok", "Маскирование", detail)


def _check_mcp(cfg, which, remote, open_remote):
    if cfg.mcp is None:
        return Check("ok", "MCP Structurizr", "не используется (нет секции mcp)")
    found = which(cfg.mcp.command)
    if not found:
        return Check("warn", "MCP Structurizr", f"команда {cfg.mcp.command} не найдена: validate и inspect будут недоступны",
                     "Установите Node.js (нужен npx) или уберите секцию mcp. Если команда есть, но не в PATH, укажите "
                     f"полный путь в {LOCAL_NAME}: mcp.structurizr.command (не в architect.yaml)")
    where = f"{cfg.mcp.command} → {found}"
    if not remote:
        return Check("ok", "MCP Structurizr", f"{where} (удалённый сервис не проверялся; --remote)")
    try:
        tools = open_remote(cfg.mcp)
    except Exception as e:
        return Check("warn", "MCP Structurizr", f"{where}; рукопожатие не удалось ({type(e).__name__})",
                     "Нужен доступ в интернет к mcp.structurizr.com; без него validate и inspect недоступны")
    return Check("ok", "MCP Structurizr", f"{where}; сервис отвечает, инструменты: {', '.join(tools)}")


def _check_prompts():
    try:
        for command in COMMANDS:
            load_prompt(command)
    except ConfigError as e:
        return Check("fail", "Промпты команд", str(e))
    return Check("ok", "Промпты команд", f"найдены: {', '.join(COMMANDS)}")


def format_checks(checks) -> str:
    lines = []
    for c in checks:
        lines.append(f"{ICONS[c.status]} {c.title}" + (f": {c.detail}" if c.detail else ""))
        if c.hint:
            lines.append(f"   → {c.hint}")
    counts = {s: sum(1 for c in checks if c.status == s) for s in ICONS}
    lines += ["", f"Итого: {counts['ok']} {ICONS['ok']}, {counts['warn']} {ICONS['warn']}, {counts['fail']} {ICONS['fail']}"]
    return "\n".join(lines)


def main(args) -> int:
    config_path = Path(args.config)
    env_files = [Path.cwd() / ".env", config_base_dir(config_path) / ".env"]
    env_loaded = load_env(env_files)
    try:
        cfg = load_config(config_path)
    except ConfigError as e:
        print(format_checks([Check("fail", "Конфиг", str(e))]))
        return 1
    checks = run_doctor(cfg, config_path=config_path, ping=args.ping, remote=args.remote,
                        env_loaded=env_loaded, env_files=env_files)
    print(format_checks(checks))
    return 1 if any(c.status == "fail" for c in checks) else 0
