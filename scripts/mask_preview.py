"""Предпросмотр маскирования: что уйдёт в LLM и MCP.
Запуск: uv run python scripts/mask_preview.py <файл или папка> [--show-masked] [--no-values] [--config файл]
Значения секретов не печатаются никогда."""
import argparse
import sys
from pathlib import Path

from architect.core.config import default_config_path, load_core_config
from architect.core.gateway import MaskingError, build_masker
from architect.core.preview import collect_files, format_report, preview_file

ap = argparse.ArgumentParser()
ap.add_argument("target", help="файл или папка")
ap.add_argument("--show-masked", action="store_true", help="напечатать замаскированный текст целиком")
ap.add_argument("--no-values", action="store_true", help="не печатать исходные значения, только заглушки и счётчики")
ap.add_argument("--config", default=default_config_path())
args = ap.parse_args()

try:
    cfg = load_core_config(args.config)
    masker = build_masker(cfg.masking.categories, cfg.masking.terms_file, notify=lambda t: print(t, file=sys.stderr))
    target = Path(args.target).expanduser()
    files = collect_files(target)
    if not files:
        raise SystemExit(f"В {target} нет текстовых файлов для предпросмотра")
    reports = [preview_file(masker, f) for f in files]
except (MaskingError, FileNotFoundError) as e:
    raise SystemExit(f"Ошибка: {e}")
print(format_report(reports, masker, root=target if target.is_dir() else None,
                    show_values=not args.no_values, show_masked=args.show_masked))
