"""Приёмка spec 002: перехват на границе HTTP, через настоящие llm.chat() и адаптер прокси."""
import json
import logging
import os

import httpx
import pytest

from architect.cli.agent import run_agent
from architect.core.gateway import Masker, Terms
from architect.cli.llm import LLMError
from architect.cli.router import FallbackChat

DSL = ('zorblax = softwareSystem "Zorblax" "почта ivan@zorblax.example, сервер 10.0.0.5, password=Sup3rS3cret"\n'
       '// про Zorblax\n')
REAL = ["Zorblax", "ivan@zorblax.example", "10.0.0.5", "Sup3rS3cret"]
API_BASE = "http://proxy.test/api/v1"


class FakeProxy:
    """Прокси GigaChat по сценарию: запрашивает файл, затем отвечает заглушками. Запоминает все запросы."""

    def __init__(self, final="Система <NAME_1>, почта <EMAIL_1>, сервер <IP_1>."):
        self.final, self.requests = final, []

    def __call__(self, url, json=None, **kw):
        self.requests.append(__import__("json").dumps(json, ensure_ascii=False))
        if len(self.requests) == 1:
            message = {"role": "assistant", "content": "",
                       "function_call": {"name": "read_file", "arguments": {"path": "model.dsl"}}}
        else:
            message = {"role": "assistant", "content": self.final}
        return httpx.Response(200, json={"choices": [{"message": message, "index": 0}]})

    def sent(self):
        return "\n".join(self.requests)


def snapshot(root):
    return {os.path.join(d, f): (os.stat(os.path.join(d, f)).st_mtime_ns, os.stat(os.path.join(d, f)).st_size)
            for d, _, files in os.walk(root) for f in files}


@pytest.fixture
def project(tmp_path):
    (tmp_path / "model.dsl").write_text(DSL, encoding="utf-8")
    return tmp_path


def masker():
    return Masker(terms=Terms(names=["Zorblax"]))


def run_with_proxy(monkeypatch, project, proxy, question="Прочитай model.dsl. Система Zorblax."):
    monkeypatch.setattr(httpx, "post", proxy)
    return run_agent("gigachat-proxy/GigaChat-3-Pro", [{"role": "user", "content": question}], project,
                     api_base=API_BASE, masker=masker())


def test_nothing_real_is_sent_to_the_proxy_and_answer_is_restored(monkeypatch, project):
    proxy = FakeProxy()
    answer = run_with_proxy(monkeypatch, project, proxy)
    assert len(proxy.requests) == 2
    for value in REAL:
        assert value not in proxy.sent(), f"{value!r} ушло в прокси"
    assert "<NAME_1>" in proxy.sent()                      # модель видела заглушки
    assert answer == "Система Zorblax, почта ivan@zorblax.example, сервер 10.0.0.5."  # а пользователю вернулись значения


def test_nothing_real_in_logs_stdout_stderr_or_new_files(monkeypatch, project, caplog, capsys):
    before = snapshot(project)
    caplog.set_level(logging.DEBUG)
    run_with_proxy(monkeypatch, project, FakeProxy())
    out = capsys.readouterr()
    noise = caplog.text + out.out + out.err
    for value in REAL:
        assert value not in noise, f"{value!r} попало в лог/вывод"
    assert snapshot(project) == before                      # ничего не записано на диск


def test_masker_state_does_not_leak_through_repr_or_str():
    m = masker()
    m.mask(DSL, dsl=True)
    for text in (repr(m), str(m), repr(m.terms)):   # ни одно значение, даже не секретное
        for value in REAL:
            assert value not in text
    assert "Sup3rS3cret" not in repr(m.replacements())  # а предпросмотр не отдаёт секреты никогда


def test_error_messages_contain_no_real_values(monkeypatch, project):
    def down(url, json=None, **kw):
        raise httpx.ConnectError("connection refused")
    monkeypatch.setattr(httpx, "post", down)
    chat = FallbackChat(["gigachat-proxy/A", "gigachat-proxy/B"], notify=lambda t: None)
    with pytest.raises(LLMError) as e:
        run_agent("x", [{"role": "user", "content": "Zorblax ivan@zorblax.example"}], project,
                  api_base=API_BASE, chat=chat, masker=masker())
    for value in REAL:
        assert value not in str(e.value)


def test_proxy_error_text_is_the_only_thing_shown_and_request_stayed_masked(monkeypatch, project):
    sent = []
    def reject(url, json=None, **kw):
        sent.append(__import__("json").dumps(json, ensure_ascii=False))
        return httpx.Response(422, text='{"message": "ошибка валидации запроса"}')
    monkeypatch.setattr(httpx, "post", reject)
    with pytest.raises(LLMError) as e:
        run_agent("gigachat-proxy/X", [{"role": "user", "content": "Zorblax ivan@zorblax.example"}], project,
                  api_base=API_BASE, masker=masker())
    assert "422" in str(e.value)
    assert not any(v in " ".join(sent) + str(e.value) for v in REAL)
