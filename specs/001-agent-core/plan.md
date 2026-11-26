# 001 — План

## Структура
```
architect-agent/
├── pyproject.toml
├── architect.yaml          # модели, роутинг, fallback
├── prompts/                # промпты команд (из .claude/commands)
└── src/architect/
    ├── config.py           # чтение architect.yaml
    ├── llm.py              # chat(): LiteLLM + адаптер прокси GigaChat (ADR 0004) + Router (fallback)
    ├── tools.py            # read_file (с песочницей) + MCP-клиент
    ├── agent.py            # цикл: LLM → tool_calls → результаты → LLM
    └── cli.py              # команды architect <cmd>
```

## Ключевые решения
- Цикл агента: `messages` + `tools` → ответ; если есть `tool_calls`, выполняем и добавляем результаты; выходим, когда tool_calls нет или достигнут лимит шагов (защита от зацикливания).
- Песочница файлов: путь разрешается и проверяется на вхождение в `--project`.
- Конфиг `architect.yaml`: `default_model`, `routes: {команда: {model, fallback: [...]}}`.
- Тесты: цикл агента проверяем на фейковой LLM (без сети).
