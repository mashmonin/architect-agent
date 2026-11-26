# 003 — План

## Структура (целевая)
```
architect-agent/
├── LICENSE                       # MIT
├── README.md                     # два режима, ограничения
├── .env.example                  # ключи для автономного режима
├── architect.yaml                # нейтральные значения по умолчанию
├── examples/
│   ├── synthetic-project/        # вымышленный проект для демо и тестов
│   └── corporate-proxy.yaml      # пример подключения GAB Studio Proxy (необязательно)
├── prompts/                      # промпты команд (данные)
└── src/architect/
    ├── core/                     # общее ядро, без LLM-зависимостей
    │   ├── gateway.py            # детекторы, Masker, словарь
    │   ├── dsl.py                # склейка !include
    │   ├── tools.py              # Tool/ToolSet, read_file, read_dsl
    │   ├── mcp_client.py         # McpSession (клиент к удалённому Structurizr)
    │   ├── structurizr.py        # validate/inspect поверх MCP
    │   ├── scan.py               # сторож: поиск чувствительных данных (на базе preview)
    │   └── config.py             # masking, mcp.structurizr (без обязательного default_model)
    ├── mcp_server/               # режим хоста: `architect mcp`
    │   └── server.py
    └── cli/                      # автономный режим (нужен extra [agent])
        ├── agent.py  llm.py  router.py  cli.py
        └── config.py             # default_model, api_base, routes
```

## Ключевые решения
- **Граница зависимостей.** `core` и `mcp_server` не импортируют `litellm`, `llm`, `agent`, `router`. Проверка — тест, запускающий `python -c "import architect.mcp_server, sys; assert 'litellm' not in sys.modules"` в отдельном процессе.
- **Extras в `pyproject.toml`:** база — `mcp`, `pyyaml`, `httpx`; extra `agent` — `litellm`. Точка входа `architect` одна: подкоманда `mcp` запускает сервер, остальные — автономный режим (при отсутствии extra — понятное сообщение).
- **MCP-сервер = обёртка над `ToolSet`.** Каждый `Tool` публикуется как MCP-инструмент; выводятся только `read_dsl`, `validate`, `inspect`, `scan` (`read_file` не нужен: у хоста свои). Корень проекта — `--project` или текущая папка; песочница прежняя.
- **Маскер в режиме хоста не используется.** Внешний инструмент `validate` отправляет на удалённый Structurizr то, что собрал; пользователь явно информирован README. Правило ADR 0007 «внешний инструмент без маскера не выполняется» в режиме хоста заменяется на явный параметр сервера `--allow-unmasked` (по умолчанию: разрешено с предупреждением в описании инструмента; вопрос на согласование в задаче 6).
- **Сторож.** `scan` переиспользует `find`/`preview_file`; значения секретов не печатаются (как `Masker.replacements`). Хук хоста — тонкая обёртка вокруг `scan`, подключается только после проверки протокола по документации.
- **Конфиг.** Общие секции (`masking`, `mcp`) читает core; `default_model`/`api_base`/`routes` — только CLI; для `architect mcp` они не обязательны.
- **Перенос модулей** в подпакеты — механический (`git mv` + замена импортов), без изменения поведения; сначала правило и тест границ, потом перенос.
- **Тесты.** MCP-сервер проверяем клиентом `McpSession`; удалённый Structurizr подменяем фейковым stdio-сервером (как в `tests/fake_mcp_server.py`). LLM для режима хоста не нужна.

## Порядок работ
A (разделение) → B (MCP-сервер) → C (CLI для релиза) → D (публикация). Приёмка spec 001 (задача 8) выполняется в части C, когда появятся адрес на уровне модели и второй провайдер.
