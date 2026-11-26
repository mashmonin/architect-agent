"""`architect init`: создать architect.yaml в текущей папке из встроенного конфига (ADR 0015)."""
import argparse
import sys
from pathlib import Path

from architect.core.config import DEFAULT_CONFIG


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="architect init", description="Создать architect.yaml из встроенного конфига, чтобы его можно было править.")
    parser.add_argument("--dir", default=".", help="куда положить файл (по умолчанию текущая папка)")
    parser.add_argument("--force", action="store_true", help="перезаписать существующий architect.yaml")
    args = parser.parse_args(argv)
    target = Path(args.dir).expanduser() / "architect.yaml"
    if target.exists() and not args.force:
        print(f"Ошибка: {target} уже есть; чтобы перезаписать, добавьте --force", file=sys.stderr)
        return 1
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(DEFAULT_CONFIG.read_text(encoding="utf-8"), encoding="utf-8")
    print(f"Создан {target}.\nДальше: выберите модель в default_model и проверьте настройку командой `architect doctor`.\n"
          "Ключи провайдеров кладите в переменные окружения или файл .env (в конфиг они не пишутся).")
    return 0
