"""Маскирование в цикле агента (spec 002, задача 5): наружу уходит только маскированное."""
import json

import pytest

from architect.cli.agent import run_agent
from architect.core.gateway import Masker, MaskingError, Terms, build_masker
from architect.cli.llm import Function, Reply, ToolCall

DSL = ('zorblax = softwareSystem "Zorblax" "Контакт ivan@zorblax.example, сервер 10.0.0.5, password=Sup3rS3cret"\n'
       '// заметка про Zorblax\n')
# реальные значения, которые не должны уйти наружу (точное написание)
SECRETS = ["Zorblax", "ivan@zorblax.example", "10.0.0.5", "Sup3rS3cret"]


class SpyLLM:
    """Фейковая LLM: отвечает по сценарию и запоминает всё, что ей отправили."""

    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def __call__(self, model, messages, **kw):
        self.calls.append(json.loads(json.dumps(messages)))  # снимок
        return self.replies.pop(0)

    def everything_sent(self):
        return json.dumps(self.calls, ensure_ascii=False)


def ask_file(path):
    return Reply(None, [ToolCall("c1", Function("read_file", json.dumps({"path": path}, ensure_ascii=False)))])


def make_masker():
    return Masker(terms=Terms(names=["Zorblax"]))


def run(spy, project, question="прочитай файл", masker=None):
    return run_agent("fake", [{"role": "user", "content": question}], project, chat=spy, masker=masker)


@pytest.fixture
def project(tmp_path):
    (tmp_path / "model.dsl").write_text(DSL, encoding="utf-8")
    return tmp_path


def test_no_real_value_ever_reaches_the_llm(project):
    spy = SpyLLM(ask_file("model.dsl"), Reply("готово"))
    run(spy, project, question="Проверь систему Zorblax, контакт ivan@zorblax.example", masker=make_masker())
    sent = spy.everything_sent()
    for secret in SECRETS:
        assert secret not in sent, f"{secret!r} ушло в LLM"
    assert len(spy.calls) == 2  # вопрос и результат файла действительно прошли через цикл


def test_dsl_file_keeps_code_and_masks_strings_and_comments(project):
    spy = SpyLLM(ask_file("model.dsl"), Reply("ок"))
    run(spy, project, masker=make_masker())
    tool_result = spy.calls[1][-1]["content"]
    assert tool_result.startswith('zorblax = softwareSystem "<NAME_1>" ')  # идентификатор цел
    assert "// заметка про <NAME_1>" in tool_result                        # комментарий замаскирован


def test_final_answer_gets_real_values_back(project):
    spy = SpyLLM(Reply("Система <NAME_1>, почта <EMAIL_1>."))
    masker = make_masker()
    answer = run(spy, project, question="Zorblax, ivan@zorblax.example", masker=masker)
    assert answer == "Система Zorblax, почта ivan@zorblax.example."


def test_same_value_same_placeholder_between_question_and_file(project):
    spy = SpyLLM(ask_file("model.dsl"), Reply("ок"))
    run(spy, project, question="Что такое Zorblax?", masker=make_masker())
    assert "<NAME_1>" in spy.calls[0][0]["content"]
    assert '"<NAME_1>"' in spy.calls[1][-1]["content"]  # то же значение — та же заглушка


def test_model_may_use_placeholder_in_path_local_tool_gets_real_path(tmp_path):
    (tmp_path / "Zorblax").mkdir()
    (tmp_path / "Zorblax" / "m.dsl").write_text('a = person "x"\n', encoding="utf-8")
    spy = SpyLLM(ask_file("<NAME_1>/m.dsl"), Reply("ок"))
    run(spy, tmp_path, question="смотри папку Zorblax", masker=make_masker())
    result = spy.calls[1][-1]["content"]
    assert result == 'a = person "x"\n'  # файл найден по настоящему пути
    # а в истории вызов остался с заглушкой, не с настоящим путём
    assert spy.calls[1][-2]["tool_calls"][0]["function"]["arguments"] == '{"path": "<NAME_1>/m.dsl"}'
    assert "Zorblax" not in spy.everything_sent()


def test_error_text_with_real_path_is_masked(tmp_path):
    spy = SpyLLM(ask_file("<NAME_1>/нет.dsl"), Reply("ок"))
    run(spy, tmp_path, question="папка Zorblax", masker=make_masker())
    error = spy.calls[1][-1]["content"]
    assert "не найден" in error and "Zorblax" not in error and "<NAME_1>" in error


def test_non_dsl_file_is_masked_in_plain_mode(tmp_path):
    (tmp_path / "notes.md").write_text("Заметка: zorblax и Zorblax\n", encoding="utf-8")
    spy = SpyLLM(ask_file("notes.md"), Reply("ок"))
    run(spy, tmp_path, masker=make_masker())
    assert "zorblax" not in spy.calls[1][-1]["content"].lower()  # вне DSL маскируется везде


def test_masking_error_on_question_sends_nothing(project, monkeypatch):
    def boom(self, text, dsl=False):
        raise MaskingError("сломалось")
    monkeypatch.setattr(Masker, "mask", boom)
    spy = SpyLLM(Reply("не должно быть вызвано"))
    with pytest.raises(MaskingError):
        run(spy, project, masker=make_masker())
    assert spy.calls == []  # fail-closed: в LLM не ушло ничего


def test_masking_error_on_tool_result_stops_before_next_request(project, monkeypatch):
    real = Masker.mask
    def fail_on_file(self, text, dsl=False):
        if dsl:
            raise MaskingError("сломалось на файле")
        return real(self, text, dsl)
    monkeypatch.setattr(Masker, "mask", fail_on_file)
    spy = SpyLLM(ask_file("model.dsl"), Reply("не должно быть вызвано"))
    with pytest.raises(MaskingError):
        run(spy, project, masker=make_masker())
    assert len(spy.calls) == 1  # файл с настоящими значениями дальше не ушёл
    assert "Sup3rS3cret" not in spy.everything_sent()


def test_without_masker_behaviour_is_unchanged(project):
    spy = SpyLLM(ask_file("model.dsl"), Reply("ок"))
    run(spy, project)
    assert "Sup3rS3cret" in spy.calls[1][-1]["content"]  # без masker маскирования нет


# ---- build_masker: предупреждения ----

def write_terms(tmp_path, text="names:\n  - Zorblax\n"):
    p = tmp_path / "terms.yaml"
    p.write_text(text, encoding="utf-8")
    return p


def build(categories, terms_file):
    notes = []
    masker = build_masker(categories, terms_file, notify=notes.append)
    return masker, notes


def test_build_masker_ok_no_warnings(tmp_path):
    masker, notes = build({"secrets", "names"}, write_terms(tmp_path))
    assert notes == [] and masker.mask("Zorblax") == "<NAME_1>"


def test_warns_when_masking_is_off(tmp_path):
    _, notes = build(set(), write_terms(tmp_path))
    assert len(notes) == 1 and "отключено" in notes[0]


def test_warns_when_names_enabled_but_dictionary_missing(tmp_path):
    _, notes = build({"names"}, tmp_path / "nope.yaml")
    assert len(notes) == 1 and "Словарь" in notes[0]


def test_no_dictionary_warning_if_names_category_is_off(tmp_path):
    _, notes = build({"secrets", "personal"}, tmp_path / "nope.yaml")
    assert notes == []


def test_broken_dictionary_stops_startup(tmp_path):
    with pytest.raises(MaskingError):
        build({"names"}, write_terms(tmp_path, "nmaes: [Zorblax]\n"))


# ---- признак DSL у результата инструмента (регрессия: ошибка с путём на .dsl утекла) ----

def test_tool_result_dsl_flag_only_for_successfully_read_dsl(tmp_path):
    from architect.core.tools import run_tool
    (tmp_path / "a.dsl").write_text("x", encoding="utf-8")
    (tmp_path / "a.md").write_text("x", encoding="utf-8")
    assert run_tool(tmp_path, "read_file", {"path": "a.dsl"}).dsl is True
    assert run_tool(tmp_path, "read_file", {"path": "a.md"}).dsl is False
    assert run_tool(tmp_path, "read_file", {"path": "нет.dsl"}).dsl is False      # ошибка — не DSL
    assert run_tool(tmp_path, "read_file", {"path": "../x.dsl"}).dsl is False     # отказ песочницы — не DSL
    assert run_tool(tmp_path, "unknown", {}).dsl is False
