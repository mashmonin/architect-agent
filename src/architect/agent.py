"""Цикл агента: LLM -> tool_calls -> результаты -> LLM (конституция п.3: просто и читаемо)."""
import json
from pathlib import Path

from architect.llm import chat as default_chat
from architect.tools import TOOL_SPECS, run_tool


def run_agent(model, messages, project, api_base=None, max_steps=10, chat=default_chat):
    """Гоняем цикл, пока модель просит инструменты. Возвращаем финальный текст.

    chat подставляется параметром, чтобы в тестах использовать фейковую LLM.
    """
    messages = list(messages)
    for _ in range(max_steps):
        reply = chat(model, messages, api_base=api_base, tools=TOOL_SPECS)
        if not reply.tool_calls:  # модель ответила — выходим
            return reply.content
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
            result = run_tool(Path(project), call.function.name, args)
            messages.append({"role": "tool", "tool_call_id": call.id,
                             "name": call.function.name, "content": result})
    return f"Остановлено: достигнут лимит {max_steps} шагов без финального ответа."
