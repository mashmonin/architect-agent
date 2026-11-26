"""Проверить связь с моделью. Запуск: uv run python scripts/hello.py
Модель и адрес берутся из architect.yaml."""
from architect.cli.config import load_config
from architect.cli.llm import LLMError, chat

cfg = load_config()
try:
    answer = chat(cfg.default_model, [{"role": "user", "content": "Ответь одним словом: привет"}], api_base=cfg.api_base)
    print(f"{cfg.default_model}: {answer.content}")
except LLMError as e:
    raise SystemExit(f"Ошибка: {e}")
