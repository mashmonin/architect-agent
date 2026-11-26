# 001 — Задачи

- [x] 0. Установить uv, `uv init`, Python ≥ 3.10, `.gitignore` (`.venv`, `.env`, `.idea`)
- [x] 1. `llm.py`: функция `chat()` с одной моделью через LiteLLM; скрипт «hello»
- [x] 2. `agent.py`: цикл с одним инструментом `read_file` + песочница + лимит шагов
- [x] 3. Тест цикла на фейковой LLM
- [x] 4. `config.py` + `architect.yaml`; перенос промптов в `prompts/`
- [x] 5. Роутер: правила команда→модель + fallback; флаг `--model`
- [ ] 6. (**spec 002 готов**) MCP-клиент Structurizr: инструменты `validate`, `inspect`; MCP — внешний инструмент: аргументы получает только маскированными (plan 002) + тест перехватом
- [ ] 7. `cli.py`: команды validate / analyze / requirements / increment
- [ ] 8. Проверка критериев приёмки на двух провайдерах; обновить README и статус в specs/README.md
