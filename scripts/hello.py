"""Задача 1: проверить связь с моделью. Запуск: uv run python scripts/hello.py"""
from architect.llm import chat, LLMError

MODEL = "gigachat-proxy/GigaChat-3-Pro"
API_BASE = "http://localhost:8081/api/v1"  # позже переедет в architect.yaml (задача 4)

try:
    answer = chat(MODEL, [{"role": "user", "content": "Ответь одним словом: привет"}], api_base=API_BASE)
    print(f"{MODEL}: {answer.content}")
except LLMError as e:
    raise SystemExit(f"Ошибка: {e}")
