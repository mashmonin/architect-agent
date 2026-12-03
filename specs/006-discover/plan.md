# 006 — План

## Что меняется
| Файл | Изменение |
|---|---|
| `src/architect/prompts/discover.md` | новый промпт (конституция, п. 2) |
| `src/architect/core/prompts.py` | команда `discover`, список «только для хоста», подстановка словаря стилей |
| `src/architect/cli/config.py` | `routes` принимает только команды автономного режима |
| README, `docs/host-mode.md`, `docs/manual-check.md`, `AGENTS.md.snippet` | как вызвать и что проверить |

Новых инструментов нет: читает и пишет файлы сам хост, `scan` и `validate` уже есть (ADR 0018).

## Подстановка словаря
В `discover.md` стоят метки `{{CONTAINER_TAGS}}` и `{{STYLES_DSL}}`; `load_prompt` заменяет их данными из `style-dictionary.yaml`. Инструмент `get_styles` (spec 005, C2) ещё не сделан, поэтому текст `styles.dsl` кладётся прямо в промпт.

## Проверка
- Тесты: промпт отдаётся MCP-сервером и `architect prompt`; метки заменены; новый тег во временном словаре попадает в промпт; `discover` не принимается в `routes`.
- Образец DSL из промпта проверяется локальным Structurizr в Docker на вымышленных именах.
