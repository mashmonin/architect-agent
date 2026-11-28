# 004 — План

## Структура
```
examples/viewer/
├── docker-compose.yml                    # образ structurizr/structurizr, команда local, режим нескольких пространств, том 1-synthetic
├── docker-compose.override.example.yml   # образец для своих проектов (в git)
└── docker-compose.override.yml           # личные пути (в .gitignore, Compose подхватывает сам)
```

## Как это работает
- Образ `structurizr/structurizr`, команда `local`. Режим включает `STRUCTURIZR_WORKSPACES=*`.
- Каждая подпапка `/usr/local/structurizr/<число>-<имя>` — отдельное рабочее пространство; число — номер в адресе `/workspace/<число>`.
- Тома монтируют настоящие папки проектов напрямую, без копирования и без симлинков (Docker на macOS симлинки за пределы тома не разыменовывает).
- `STRUCTURIZR_AUTOREFRESHINTERVAL=2000`: страницы диаграмм сами обновляются при изменении файлов.
- Базовый `docker-compose.yml` содержит только демо-проект и безопасен для публикации; личное добавляет override.

## Тесты
- `tests/test_viewer_compose.py`: YAML корректен, `STRUCTURIZR_WORKSPACES` = `*`, тома базового файла относительные (`../synthetic-project/...`), override-файл игнорируется git (`git check-ignore`).
- Живая проверка с Docker вручную (в обычный прогон не входит): `docker compose up -d`, коды 200.

## Риски
- Версия Structurizr изменит имена настроек. Смягчение: версия записана в spec; образ при необходимости закрепляется тегом.
- Забытый запуск оставит контейнер на порту 8083. Смягчение: `docker compose down` описан в README.
