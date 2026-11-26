"""Единственное место, где проект общается с LLM (конституция п.1).

Остальной код вызывает только chat() и не знает, какой это провайдер.
"""
import litellm


class LLMError(Exception):
    """Понятная ошибка вместо длинного стека исключений провайдера."""


def chat(model, messages, api_base=None, tools=None, timeout=60):
    """Отправить сообщения модели и вернуть её ответ (объект message).

    model    -- строка LiteLLM, например "openai/GigaChat-3-Pro"
    messages -- список {"role": "user"|"system"|"assistant", "content": "..."}
    api_base -- адрес OpenAI-совместимого API (например, корпоративный прокси)
    tools    -- описания инструментов (пригодится в задаче 2)
    """
    try:
        response = litellm.completion(
            model=model,
            messages=messages,
            api_base=api_base,
            # прокси не требует ключ, но OpenAI-клиент без него не стартует
            api_key="not-needed" if api_base else None,
            tools=tools,
            timeout=timeout,
        )
    except Exception as e:
        raise LLMError(f"Модель {model} недоступна ({api_base}): {e}") from e
    return response.choices[0].message
