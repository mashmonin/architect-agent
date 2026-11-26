"""Проверить связь с моделью. Запуск: uv run python scripts/hello.py
Модель и адрес берутся из architect.yaml."""
from architect.cli.config import load_config
from architect.cli.llm import LLMError
from architect.cli.router import FallbackChat

cfg = load_config()
chat = FallbackChat([cfg.default_model], settings_for=cfg.settings_for)   # адрес, сертификаты и ключ — из models
try:
    answer = chat(cfg.default_model, [{"role": "user", "content": "Ответь одним словом: привет"}])
    print(f"{cfg.default_model}: {answer.content}")
except LLMError as e:
    raise SystemExit(f"Ошибка: {e}")
