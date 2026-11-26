"""Агент с read_file, validate/inspect (MCP), роутером и маскированием.
Запуск: uv run python scripts/ask.py <проект> "<вопрос>" [--command validate] [--model M] [--config файл]"""
import argparse
import sys

from architect.cli.agent import run_agent
from architect.cli.config import load_config
from architect.core.config import default_config_path
from architect.core.gateway import MaskingError, build_masker
from architect.cli.llm import LLMError
from architect.cli.router import FallbackChat, resolve_chain
from architect.core.structurizr import open_tools


def warn(text):
    print(text, file=sys.stderr)


ap = argparse.ArgumentParser()
ap.add_argument("project")
ap.add_argument("question")
ap.add_argument("--command", default=None, help="по какому правилу routes выбрать модель")
ap.add_argument("--model", default=None, help="разовая смена модели (без fallback)")
ap.add_argument("--config", default=default_config_path())
args = ap.parse_args()

cfg = load_config(args.config)
chain = resolve_chain(cfg, args.command, args.model)
chat = FallbackChat(chain, notify=warn, settings_for=cfg.settings_for)
try:
    masker = build_masker(cfg.masking.categories, cfg.masking.terms_file, notify=warn)
    with open_tools(cfg.mcp, notify=warn) as tools:
        print(run_agent(chain[0], [{"role": "user", "content": args.question}], args.project,
                        max_steps=cfg.max_steps, chat=chat, masker=masker, tools=tools))
except (LLMError, MaskingError) as e:
    raise SystemExit(f"Ошибка: {e}")
print(f"[модель: {chat.current}]", file=sys.stderr)
