"""Как настройки модели доходят до вызова: адаптер, LiteLLM, цепочка fallback, ключи (spec 003, C1, ADR 0013)."""
import json
from pathlib import Path

import httpx
import pytest

from architect.cli import llm
from architect.cli.config import ModelSettings
from architect.cli.llm import LLMError, Reply
from architect.cli.router import FallbackChat

SECRET = "sk-Sup3rS3cretKeyValue1234567890"
MSGS = [{"role": "user", "content": "hi"}]


# ---- адаптер прокси: цепочка сертификатов ----

class FakePost:
    def __init__(self):
        self.kwargs = {}

    def __call__(self, url, json=None, **kw):
        self.kwargs = kw
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})


def test_ca_bundle_is_passed_to_the_proxy_call_as_verify(monkeypatch, tmp_path):
    post = FakePost()
    monkeypatch.setattr(httpx, "post", post)
    llm.chat("gigachat-proxy/A", MSGS, api_base="https://p/api/v1", ca_bundle=tmp_path / "ca.pem")
    assert post.kwargs["verify"] == str(tmp_path / "ca.pem")


def test_without_ca_bundle_system_certificates_are_used(monkeypatch):
    post = FakePost()
    monkeypatch.setattr(httpx, "post", post)
    llm.chat("gigachat-proxy/A", MSGS, api_base="http://localhost:8081/api/v1")
    assert post.kwargs.get("verify", True) is True


# ---- LiteLLM: ключи ----

class FakeLiteLLM:
    def __init__(self, missing=None, exc=None):
        self.kwargs, self.missing, self.exc = {}, missing, exc

    def completion(self, **kw):
        self.kwargs = kw
        if self.exc:
            raise self.exc
        message = type("M", (), {"content": "ok", "tool_calls": None})()
        return type("R", (), {"choices": [type("C", (), {"message": message})()]})()

    def validate_environment(self, model):
        if self.missing is None:
            return {"keys_in_environment": True, "missing_keys": []}
        print("\x1b[1;31mProvider List: https://docs.litellm.ai/docs/providers\x1b[0m")   # так LiteLLM мусорит
        return {"keys_in_environment": False, "missing_keys": self.missing}


@pytest.fixture
def lite(monkeypatch):
    def install(**kw):
        fake = FakeLiteLLM(**kw)
        monkeypatch.setattr(llm, "litellm", fake)
        return fake
    return install


def test_explicit_api_key_and_base_reach_litellm(lite):
    fake = lite()
    llm.chat("openrouter/m", MSGS, api_base="https://x/v1", api_key=SECRET)
    assert fake.kwargs["api_key"] == SECRET and fake.kwargs["api_base"] == "https://x/v1"


def test_custom_endpoint_without_a_key_gets_a_placeholder(lite):
    fake = lite(missing=["OPENAI_API_KEY"])
    llm.chat("openai/m", MSGS, api_base="http://localhost:1234/v1")      # свой сервер ключа не требует
    assert fake.kwargs["api_key"] == "not-needed"


def test_missing_provider_key_is_a_clear_error_naming_the_variable(lite):
    lite(missing=["OPENROUTER_API_KEY"])
    with pytest.raises(LLMError) as e:
        llm.chat("openrouter/m", MSGS)
    text = str(e.value)
    assert "OPENROUTER_API_KEY" in text and ".env" in text


def test_any_of_several_variables_is_said_so(lite):
    lite(missing=["GOOGLE_API_KEY", "GEMINI_API_KEY"])
    with pytest.raises(LLMError, match="одна из"):
        llm.chat("gemini/m", MSGS)


def test_ollama_needs_no_key_even_though_litellm_asks_for_a_base(lite):
    fake = lite(missing=["OLLAMA_API_BASE"])
    llm.chat("ollama/llama3", MSGS)
    assert fake.kwargs["model"] == "ollama/llama3"


def test_litellm_noise_does_not_reach_the_terminal(lite, capsys):
    lite(missing=["OPENROUTER_API_KEY"])
    with pytest.raises(LLMError):
        llm.chat("openrouter/m", MSGS)
    out = capsys.readouterr()
    assert "Provider List" not in out.out + out.err


def test_the_key_never_appears_in_error_messages(lite):
    lite(exc=RuntimeError(f"401 Unauthorized for key {SECRET}"))
    with pytest.raises(LLMError) as e:
        llm.chat("openrouter/m", MSGS, api_key=SECRET)
    assert SECRET not in str(e.value) and "***" in str(e.value)


# ---- цепочка fallback: настройки у каждой модели свои ----

class Recorder:
    def __init__(self, failing=()):
        self.calls, self.failing = [], set(failing)

    def __call__(self, model, messages, **kw):
        self.calls.append((model, kw))
        if model in self.failing:
            raise LLMError("лежит")
        return Reply("ok")


SETTINGS = {
    "gigachat-proxy/A": ModelSettings(api_base="https://p/api/v1", ca_bundle=Path("/ca.pem"), timeout=90),
    "openrouter/b": ModelSettings(api_key_env="MY_OR_KEY"),
}


def settings_for(model):
    return SETTINGS.get(model, ModelSettings())


def test_each_model_in_the_chain_gets_its_own_settings(monkeypatch):
    monkeypatch.setenv("MY_OR_KEY", SECRET)
    rec = Recorder(failing={"gigachat-proxy/A"})
    chat = FallbackChat(["gigachat-proxy/A", "openrouter/b"], chat=rec, settings_for=settings_for)
    chat("gigachat-proxy/A", MSGS, tools=None)
    (m1, kw1), (m2, kw2) = rec.calls
    assert kw1["api_base"] == "https://p/api/v1" and kw1["ca_bundle"] == Path("/ca.pem") and kw1["timeout"] == 90
    assert "api_base" not in kw2 or kw2["api_base"] is None          # адрес прокси не утёк на OpenRouter
    assert kw2["api_key"] == SECRET and "ca_bundle" not in kw2 and "timeout" not in kw2


def test_a_named_but_unset_variable_fails_that_model_without_a_value_and_the_chain_goes_on(monkeypatch):
    monkeypatch.delenv("MY_OR_KEY", raising=False)
    rec = Recorder()
    notes = []
    chat = FallbackChat(["openrouter/b", "gigachat-proxy/A"], chat=rec, settings_for=settings_for, notify=notes.append)
    chat("openrouter/b", MSGS)
    assert [m for m, _ in rec.calls] == ["gigachat-proxy/A"]
    assert "MY_OR_KEY" in notes[0]


def test_when_every_model_fails_the_error_names_the_missing_variable(monkeypatch):
    monkeypatch.delenv("MY_OR_KEY", raising=False)
    chat = FallbackChat(["openrouter/b"], chat=Recorder(), settings_for=settings_for)
    with pytest.raises(LLMError, match="MY_OR_KEY"):
        chat("openrouter/b", MSGS)


def test_without_settings_for_behaviour_is_unchanged():
    rec = Recorder()
    FallbackChat(["a"], chat=rec)("a", MSGS, api_base="http://x")
    assert rec.calls == [("a", {"api_base": "http://x"})]


def test_a_long_reason_in_the_switch_notice_is_cut_at_a_word_boundary():
    notes = []
    rec = Recorder(failing={"a"})
    rec_fail = lambda model, messages, **kw: (_ for _ in ()).throw(LLMError("слово " * 60)) if model == "a" else Reply("ok")
    FallbackChat(["a", "b"], chat=rec_fail, notify=notes.append)("a", MSGS)
    reason = notes[0].split("(", 1)[1].rsplit(")", 1)[0]
    assert reason.endswith("…") and len(reason) <= 141 and not reason.rstrip("…").endswith("слов")   # не оборвано на середине слова
