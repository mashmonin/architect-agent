"""Цикл агента: LLM -> tool_calls -> результаты -> LLM (конституция п.3: просто и читаемо).

Маскирование (spec 002): в историю сообщений, уходящую в chat(), содержимое попадает
только через masker.mask(). Ответы модели уже «в маскированном пространстве»; аргументы
локальных инструментов размаскируются на время выполнения, итоговый ответ — на выходе.
"""
import json
from pathlib import Path

from architect.cli.llm import chat as default_chat
from architect.core.tools import default_tools


def run_agent(model, messages, project, api_base=None, max_steps=10, chat=default_chat, masker=None, tools=None, on_tool=None):
    """Гоняем цикл, пока модель просит инструменты. Возвращаем финальный текст.

    chat подставляется параметром, чтобы в тестах использовать фейковую LLM.
    masker -- Masker; без него маскирования нет (CLI всегда его передаёт), а внешние инструменты не работают.
    tools  -- ToolSet; по умолчанию только read_file.
    on_tool -- колбэк on_tool(name, args, result): журнал вызовов с настоящими значениями (остаётся локально).
    Ошибка маскирования (MaskingError) останавливает агента: ничего не отправляется.
    """
    tools = tools or default_tools()
    if masker is not None:
        messages = [{**m, "content": masker.mask(m["content"])} for m in messages]
    else:
        messages = list(messages)

    for _ in range(max_steps):
        reply = chat(model, messages, api_base=api_base, tools=tools.specs)
        if not reply.tool_calls:  # модель ответила — выходим
            return _restore(masker, reply.content)
        messages.append({  # запрос инструментов сохраняем в историю обычным словарём
            "role": "assistant", "content": reply.content or "",
            "tool_calls": [{"id": c.id, "type": "function",
                            "function": {"name": c.function.name, "arguments": c.function.arguments}}
                           for c in reply.tool_calls],
        })
        for call in reply.tool_calls:
            try:
                args = json.loads(call.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            args = _restore(masker, args)  # локальный инструмент работает с настоящими значениями
            result = tools.run(Path(project), call.function.name, args, masker)
            if on_tool is not None:
                on_tool(call.function.name, args, result)
            text = result.text
            if masker is not None:  # результат (и текст ошибки) — только маскированным
                text = masker.mask(text, dsl=result.dsl)
            messages.append({"role": "tool", "tool_call_id": call.id,
                             "name": call.function.name, "content": text})
    return f"Остановлено: достигнут лимит {max_steps} шагов без финального ответа."


def _restore(masker, value):
    """Вернуть настоящие значения вместо заглушек во всех строках (в том числе вложенных)."""
    if masker is None:
        return value
    if isinstance(value, str):
        return masker.unmask(value)
    if isinstance(value, dict):
        return {k: _restore(masker, v) for k, v in value.items()}
    if isinstance(value, list):
        return [_restore(masker, v) for v in value]
    return value
