"""Агент с read_file. Запуск: uv run python scripts/ask.py <проект> "<вопрос>"
Модель и адрес берутся из architect.yaml."""
import sys

from architect.agent import run_agent
from architect.config import load_config

cfg = load_config()
project, question = sys.argv[1], sys.argv[2]
print(run_agent(cfg.default_model, [{"role": "user", "content": question}], project,
                api_base=cfg.api_base, max_steps=cfg.max_steps))
