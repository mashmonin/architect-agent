"""Загрузка .env без новых зависимостей (конституция п.5: ключи — только в окружении). Значения нигде не печатаются."""
import os
import re
from pathlib import Path

_LINE = re.compile(r"^(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$")


def load_env(paths) -> list:
    """Прочитать .env-файлы по порядку. Уже заданные переменные не перезаписываются (и более ранний файл
    главнее более позднего). Возвращает только ИМЕНА загруженных переменных."""
    loaded = []
    for path in paths:
        try:
            text = Path(path).read_text(encoding="utf-8")
        except OSError:
            continue
        for raw in text.splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            match = _LINE.match(line)
            if not match:
                continue
            name, value = match.group(1), match.group(2).strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
                value = value[1:-1]
            if name not in os.environ:
                os.environ[name] = value
                loaded.append(name)
    return loaded
