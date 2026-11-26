"""Тесты роутера моделей (задача 5) — без сети."""
import pytest

from architect.cli.agent import run_agent
from architect.cli.config import Config, Route
from architect.cli.llm import LLMError, Reply
from architect.cli.router import FallbackChat, resolve_chain

CFG = Config(default_model="default", routes={"validate": Route("fast", ["strong", "backup"])})


def test_chain_from_route():
    assert resolve_chain(CFG, "validate") == ["fast", "strong", "backup"]


def test_chain_default_when_no_rule():
    assert resolve_chain(CFG, "analyze") == ["default"]
    assert resolve_chain(CFG, None) == ["default"]


def test_override_replaces_chain_without_fallback():
    assert resolve_chain(CFG, "validate", override="ollama/llama3") == ["ollama/llama3"]


class FakeChat:
    """Модели из down падают с LLMError, остальные отвечают своим именем."""

    def __init__(self, down=()):
        self.down, self.calls = set(down), []

    def __call__(self, model, messages, **kw):
        self.calls.append(model)
        if model in self.down:
            raise LLMError(f"{model} лежит")
        return Reply(f"ответ {model}")


def test_primary_works_no_fallback_no_notification():
    notes, fake = [], FakeChat()
    chat = FallbackChat(["a", "b"], notify=notes.append, chat=fake)
    assert chat("a", []).content == "ответ a"
    assert fake.calls == ["a"] and notes == []


def test_falls_back_and_notifies():
    notes, fake = [], FakeChat(down={"a"})
    chat = FallbackChat(["a", "b"], notify=notes.append, chat=fake)
    assert chat("a", []).content == "ответ b"
    assert len(notes) == 1 and "a" in notes[0] and "b" in notes[0]
    assert chat.current == "b"


def test_switch_is_sticky_dead_model_not_retried():
    fake = FakeChat(down={"a"})
    chat = FallbackChat(["a", "b"], chat=fake)
    chat("a", [])
    chat("a", [])
    assert fake.calls == ["a", "b", "b"]


def test_walks_whole_chain():
    fake = FakeChat(down={"a", "b"})
    assert FallbackChat(["a", "b", "c"], chat=fake)("a", []).content == "ответ c"


def test_all_down_gives_clear_error_listing_every_model():
    chat = FallbackChat(["a", "b"], chat=FakeChat(down={"a", "b"}))
    with pytest.raises(LLMError) as e:
        chat("a", [])
    assert "a: " in str(e.value) and "b: " in str(e.value)


def test_works_inside_agent_loop(tmp_path):
    chat = FallbackChat(["a", "b"], chat=FakeChat(down={"a"}))
    assert run_agent("a", [{"role": "user", "content": "q"}], tmp_path, chat=chat) == "ответ b"
