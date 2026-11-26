"""Единственное место, где проект общается с LLM (конституция п.1).

Остальной код вызывает только chat() и не знает, какой это провайдер.
Формат снаружи — OpenAI: tools -> reply.tool_calls, сообщения role=tool.
"""
import contextlib
import io
import json
import os
import uuid
from dataclasses import dataclass, field

import httpx

# LiteLLM по умолчанию подгружает с GitHub таблицу цен моделей. Цены нам не нужны, а скрытый сетевой запрос
# при старте в закрытой сети только мешает: отключаем, если пользователь не задал значение сам.
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

import litellm  # noqa: E402  (импорт после настройки окружения — намеренно)

from architect.cli.config import PROXY_PREFIX  # модели корпоративного прокси (ADR 0004)

KEY_HINT = "Задайте её в окружении или в файле .env (образец — .env.example)."


class LLMError(Exception):
    """Понятная ошибка вместо длинного стека исключений провайдера."""


@dataclass
class Function:
    name: str
    arguments: str  # JSON-строка, как в OpenAI


@dataclass
class ToolCall:
    id: str
    function: Function
    type: str = "function"


@dataclass
class Reply:
    content: str | None
    tool_calls: list = field(default_factory=list)


def chat(model, messages, api_base=None, tools=None, timeout=60, ca_bundle=None, api_key=None):
    """Отправить сообщения модели и вернуть ответ с полями .content и .tool_calls.

    model     -- "gigachat-proxy/GigaChat-3-Pro" (адаптер) или строка LiteLLM, например "openrouter/..."
    messages  -- список словарей в OpenAI-формате
    api_base  -- адрес API (для прокси обязателен)
    tools     -- описания инструментов в OpenAI-формате
    ca_bundle -- цепочка сертификатов (только для адаптера прокси)
    api_key   -- ключ из окружения (его значение никогда не попадает в тексты ошибок)
    """
    try:
        if model.startswith(PROXY_PREFIX):
            return _chat_gigachat_proxy(model[len(PROXY_PREFIX):], messages, api_base, tools, timeout, ca_bundle)
        if api_key is None and not api_base:
            missing = _missing_key_message(model)
            if missing:
                raise LLMError(missing)
        response = litellm.completion(
            model=model, messages=messages, api_base=api_base, tools=tools, timeout=timeout,
            api_key=api_key or ("not-needed" if api_base else None),
        )
        return response.choices[0].message
    except LLMError:
        raise
    except Exception as e:
        raise LLMError(f"Модель {model} недоступна ({api_base}): {_redact(str(e), api_key)}") from None  # без цепочки: в ней мог быть ключ


def _redact(text, *secrets):
    """Убрать значения ключей из текста ошибки."""
    for secret in secrets:
        if secret and len(secret) >= 8:
            text = text.replace(secret, "***")
    return text


def _missing_key_message(model):
    """Понятное сообщение, если для провайдера не задана переменная с ключом (значений не называем)."""
    buffer = io.StringIO()
    try:
        with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):  # LiteLLM мусорит в вывод
            info = litellm.validate_environment(model)
    except Exception:
        return None
    if info.get("keys_in_environment", True):
        return None
    names = [n for n in info.get("missing_keys", []) if n.endswith("KEY")]  # у Ollama «ключа» нет (OLLAMA_API_BASE)
    if not names:
        return None
    which = f"переменная окружения {names[0]}" if len(names) == 1 else f"одна из переменных окружения: {', '.join(names)}"
    return f"Для модели {model} не задан ключ: {which}. {KEY_HINT}"


# ---- адаптер прокси GigaChat: OpenAI-формат <-> нативные functions ----

def _chat_gigachat_proxy(model, messages, api_base, tools, timeout, ca_bundle=None):
    if not api_base:
        raise LLMError("Для gigachat-proxy/ нужен api_base")
    body = {"model": model, "messages": [_to_proxy_message(m) for m in messages]}
    if tools:
        body["functions"] = [t["function"] for t in tools]  # tools -> functions
    options = {"verify": str(ca_bundle)} if ca_bundle else {}
    resp = httpx.post(f"{api_base.rstrip('/')}/chat/completions", json=body, timeout=timeout, **options)
    if resp.status_code != 200:
        raise LLMError(f"Прокси вернул {resp.status_code}: {resp.text[:300]}")
    message = resp.json()["choices"][0]["message"]
    reply = Reply(content=message.get("content") or None)
    call = message.get("function_call")
    if call:  # function_call -> tool_calls (arguments снова строкой)
        args = call.get("arguments", {})
        if not isinstance(args, str):
            args = json.dumps(args, ensure_ascii=False)
        reply.tool_calls = [ToolCall(call.get("id") or str(uuid.uuid4()), Function(call["name"], args))]
    return reply


def _to_proxy_message(m):
    """Сообщение OpenAI-формата -> нативный формат прокси."""
    if m["role"] == "assistant" and m.get("tool_calls"):
        fn = m["tool_calls"][0]["function"]  # прокси отдаёт один вызов за ответ
        return {"role": "assistant", "content": m.get("content") or "",
                "function_call": {"name": fn["name"], "arguments": json.loads(fn["arguments"] or "{}")}}
    if m["role"] == "tool":
        return {"role": "function", "name": m["name"], "content": _as_json(m["content"])}
    return m


def _as_json(text):
    """Прокси требует, чтобы результат функции был JSON; обычный текст оборачиваем."""
    try:
        json.loads(text)
        return text
    except ValueError:
        return json.dumps({"result": text}, ensure_ascii=False)
