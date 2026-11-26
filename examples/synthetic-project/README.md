# Демонстрационный проект

Вымышленная клиника «Zorblax Clinic»: небольшая модель Structurizr DSL с `!include` в нескольких файлах. **Все данные вымышлены.** Секреты (пароль, email, телефон, IP, ссылка) подложены намеренно: на них проверяются `architect scan`, хук-сторож и маскирование.

| Файл | Что в нём |
|---|---|
| `structurizr/workspace.dsl` | корректная модель; `validate` должен ответить `OK` |
| `structurizr/workspace-broken.dsl` | та же модель со ссылкой на несуществующий элемент: `validate` находит ошибку, номер строки расшифровывается до файла |
| `structurizr/domains/portal/model.dsl` | подложенные «секреты» в строках и комментариях |
| `architect.yaml`, `terms.example.yaml` | настройки проекта и словарь вымышленных названий |

Быстрые проверки (из корня репозитория):

```
uv run architect scan examples/synthetic-project              # где лежат подложенные данные; значений в отчёте нет
uv run python scripts/mask_preview.py examples/synthetic-project --config examples/synthetic-project/architect.yaml
uv run architect mcp --project examples/synthetic-project     # MCP-сервер для Claude Code / Codex
```

Пошаговая ручная проверка в Claude Code — в [`docs/manual-check.md`](../../docs/manual-check.md).
