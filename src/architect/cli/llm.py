"""Единственное место, где проект общается с LLM (конституция п.1).

Остальной код вызывает только chat() и не знает, какой это провайдер.
Формат снаружи — OpenAI: tools -> reply.tool_calls, сообщения role=tool.
"""
import json
import uuid
from dataclasses import dataclass, field

import httpx
import litellm

PROXY_PREFIX = "gigachat-proxy/"  # модели корпоративного прокси (ADR 0004)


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


def chat(model, messages, api_base=None, tools=None, timeout=60):
    """Отправить сообщения модели и вернуть ответ с полями .content и .tool_calls.

    model    -- "gigachat-proxy/GigaChat-3-Pro" (адаптер) или строка LiteLLM, например "openai/gpt-4o"
    messages -- список словарей в OpenAI-формате
    api_base -- адрес API (для прокси обязателен)
    tools    -- описания инструментов в OpenAI-формате
    """
    try:
        if model.startswith(PROXY_PREFIX):
            return _chat_gigachat_proxy(model[len(PROXY_PREFIX):], messages, api_base, tools, timeout)
        response = litellm.completion(
            model=model, messages=messages, api_base=api_base, tools=tools, timeout=timeout,
            api_key="not-needed" if api_base else None,
        )
        return response.choices[0].message
    except LLMError:
        raise
    except Exception as e:
        raise LLMError(f"Модель {model} недоступна ({api_base}): {e}") from e


# ---- адаптер прокси GigaChat: OpenAI-формат <-> нативные functions ----

def _chat_gigachat_proxy(model, messages, api_base, tools, timeout):
    if not api_base:
        raise LLMError("Для gigachat-proxy/ нужен api_base")
    body = {"model": model, "messages": [_to_proxy_message(m) for m in messages]}
    if tools:
        body["functions"] = [t["function"] for t in tools]  # tools -> functions
    resp = httpx.post(f"{api_base.rstrip('/')}/chat/completions", json=body, timeout=timeout)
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
