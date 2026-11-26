"""Тесты Masker: замена на заглушки и возврат значений (spec 002, задача 2)."""
import pytest

from architect.core import gateway
from architect.core.gateway import Masker, MaskingError

SAMPLE = ("Связь: ivan@zorblax.example, сервер 10.20.30.40, password=Sup3rS3cret, "
          "wiki https://wiki.company.ru/p, тел. +7 (495) 123-45-67")
VALUES = ["ivan@zorblax.example", "10.20.30.40", "Sup3rS3cret", "https://wiki.company.ru/p", "+7 (495) 123-45-67"]


def test_values_are_replaced_by_placeholders():
    masked = Masker().mask(SAMPLE)
    for value in VALUES:
        assert value not in masked
    for ph in ("<EMAIL_1>", "<IP_1>", "<SECRET_1>", "<URL_1>", "<PHONE_1>"):
        assert ph in masked
    assert "password=<SECRET_1>" in masked  # имя поля остаётся, прячется только значение


def test_same_value_same_placeholder_different_values_different():
    m = Masker()
    masked = m.mask("a@x.ru b@x.ru a@x.ru")
    assert masked == "<EMAIL_1> <EMAIL_2> <EMAIL_1>"


def test_numbering_is_per_kind():
    assert Masker().mask("a@x.ru 10.0.0.1 b@x.ru 10.0.0.2") == "<EMAIL_1> <IP_1> <EMAIL_2> <IP_2>"


def test_consistent_across_calls_same_masker():
    m = Masker()
    assert m.mask("ivan@x.ru") == "<EMAIL_1>"
    assert m.mask("снова ivan@x.ru и petr@x.ru") == "снова <EMAIL_1> и <EMAIL_2>"


def test_round_trip():
    m = Masker()
    assert m.unmask(m.mask(SAMPLE)) == SAMPLE


@pytest.mark.parametrize("text", ["", "без чувствительного", "только пробелы   ", "a@x.ru"])
def test_round_trip_edge_cases(text):
    m = Masker()
    assert m.unmask(m.mask(text)) == text


def test_mask_is_idempotent():
    m = Masker()
    once = m.mask(SAMPLE)
    assert m.mask(once) == once
    assert Masker().mask(once) == once  # и на новом Masker заглушки не трогаются


def test_unmask_works_on_model_answer_not_just_our_text():
    m = Masker()
    m.mask(SAMPLE)
    assert m.unmask("Пишите на <EMAIL_1>, сервер <IP_1>.") == "Пишите на ivan@zorblax.example, сервер 10.20.30.40."


@pytest.mark.parametrize("distorted", ["<email_1>", "< EMAIL 1 >", "<EMAIL-1>", "\\<EMAIL_1\\>", "<Email_1>"])
def test_unmask_tolerates_small_distortions(distorted):
    m = Masker()
    m.mask("ivan@x.ru")
    assert m.unmask(f"почта {distorted}!") == "почта ivan@x.ru!"


def test_unknown_placeholders_stay_as_is():
    m = Masker()
    m.mask("ivan@x.ru")
    assert m.unmask("<EMAIL_7> <FOO_1> <IP_1>") == "<EMAIL_7> <FOO_1> <IP_1>"


def test_unmask_is_single_pass():
    m = Masker()
    m.mask("a@x.ru")
    m.mask("b@x.ru")
    # подставленное значение заново не сканируется
    assert m.unmask("<EMAIL_1><EMAIL_2>") == "a@x.rub@x.ru"


def test_categories_are_respected():
    m = Masker(categories={"personal"})
    assert m.mask("a@x.ru 10.0.0.1 password=zzzz") == "<EMAIL_1> 10.0.0.1 password=zzzz"


def test_counts_show_numbers_only():
    m = Masker()
    m.mask("a@x.ru b@x.ru a@x.ru 10.0.0.1")
    assert m.counts() == {"EMAIL": 2, "IP": 1}


def test_repr_does_not_leak_values():
    m = Masker()
    m.mask(SAMPLE)
    text = repr(m) + str(m)
    for value in VALUES:
        assert value not in text


def test_non_string_input_is_rejected():
    with pytest.raises(MaskingError):
        Masker().mask(None)


def test_internal_failure_is_fail_closed_and_does_not_leak(monkeypatch):
    def broken(text, categories, terms=None, dsl=False):
        raise ValueError(f"упало на {text}")  # исходная ошибка содержит текст
    monkeypatch.setattr(gateway, "find", broken)
    with pytest.raises(MaskingError) as e:
        Masker().mask("password=Sup3rS3cret")
    assert "Sup3rS3cret" not in str(e.value)
    assert e.value.__suppress_context__  # оригинальная ошибка не попадёт в трассировку
