"""Задача 2: агент с read_file. Запуск: uv run python scripts/ask.py <проект> "<вопрос>" """
import sys
from architect.agent import run_agent

MODEL = "gigachat-proxy/GigaChat-3-Pro"
API_BASE = "http://localhost:8081/api/v1"  # позже переедет в architect.yaml (задача 4)

project, question = sys.argv[1], sys.argv[2]
print(run_agent(MODEL, [{"role": "user", "content": question}], project, api_base=API_BASE))
