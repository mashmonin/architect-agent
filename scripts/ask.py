"""Агент с read_file и роутером.
Запуск: uv run python scripts/ask.py <проект> "<вопрос>" [--command validate] [--model M] [--config файл]"""
import argparse
import sys

from architect.agent import run_agent
from architect.config import DEFAULT_CONFIG, load_config
from architect.llm import LLMError
from architect.router import FallbackChat, resolve_chain

ap = argparse.ArgumentParser()
ap.add_argument("project")
ap.add_argument("question")
ap.add_argument("--command", default=None, help="по какому правилу routes выбрать модель")
ap.add_argument("--model", default=None, help="разовая смена модели (без fallback)")
ap.add_argument("--config", default=DEFAULT_CONFIG)
args = ap.parse_args()

cfg = load_config(args.config)
chain = resolve_chain(cfg, args.command, args.model)
chat = FallbackChat(chain, notify=lambda t: print(t, file=sys.stderr))
try:
    print(run_agent(chain[0], [{"role": "user", "content": args.question}], args.project,
                    api_base=cfg.api_base, max_steps=cfg.max_steps, chat=chat))
except LLMError as e:
    raise SystemExit(f"Ошибка: {e}")
print(f"[модель: {chat.current}]", file=sys.stderr)
