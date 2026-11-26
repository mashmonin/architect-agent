"""Тесты словаря названий и ФИО (spec 002, задача 3)."""
from pathlib import Path

import pytest

from architect.core.gateway import Masker, MaskingError, Terms, find, load_terms

REPO = Path(__file__).resolve().parents[1]


def found(text, terms, **kw):
    return [(m.kind, text[m.start:m.end]) for m in find(text, terms=terms, **kw)]


def write(tmp_path, text):
    p = tmp_path / "masking.local.yaml"
    p.write_text(text, encoding="utf-8")
    return p


# ---- поиск по словарю ----

def test_finds_names_and_people():
    terms = Terms(names=["Zorblax"], people=["Иванов Иван"])
    assert found("Система Zorblax, автор Иванов Иван", terms) == [("NAME", "Zorblax"), ("PERSON", "Иванов Иван")]


def test_case_insensitive_keeps_original_text():
    assert found("ZORBLAX и zorblax", Terms(names=["Zorblax"])) == [("NAME", "ZORBLAX"), ("NAME", "zorblax")]


def test_whole_word_only():
    terms = Terms(names=["Zorblax"])
    assert found("Zorblaxical и MyZorblax", terms) == []
    assert found("(Zorblax), Zorblax.", terms) == [("NAME", "Zorblax"), ("NAME", "Zorblax")]


def test_longest_match_wins():
    terms = Terms(names=["Zorblax", "Zorblax Clinic"])
    assert found("Zorblax Clinic и Zorblax", terms) == [("NAME", "Zorblax Clinic"), ("NAME", "Zorblax")]


def test_whitespace_inside_term_is_flexible():
    assert found("Сервис   записи\nк врачу", Terms(names=["Сервис записи к врачу"])) == [("NAME", "Сервис   записи\nк врачу")]


def test_special_characters_in_term_are_literal():
    assert found("ООО «Лава+Мед» (v2.0)", Terms(names=["Лава+Мед", "v2.0"])) == [("NAME", "Лава+Мед"), ("NAME", "v2.0")]


def test_email_containing_name_stays_one_email():
    assert found("ivan@zorblax.example", Terms(names=["zorblax"])) == [("EMAIL", "ivan@zorblax.example")]


def test_categories_filter_applies_to_terms():
    terms = Terms(names=["Zorblax"], people=["Иванов Иван"])
    text = "Zorblax Иванов Иван"
    assert found(text, terms, categories={"names"}) == [("NAME", "Zorblax")]
    assert found(text, terms, categories={"personal"}) == [("PERSON", "Иванов Иван")]
    assert found(text, terms, categories={"secrets"}) == []


def test_no_terms_no_name_matches():
    assert found("Zorblax", None) == []
    assert found("Zorblax", Terms()) == []


# ---- Masker со словарём ----

def test_masker_masks_names_and_restores_them():
    m = Masker(terms=Terms(names=["Zorblax"], people=["Иванов Иван"]))
    text = "Zorblax: владелец Иванов Иван, снова Zorblax"
    masked = m.mask(text)
    assert masked == "<NAME_1>: владелец <PERSON_1>, снова <NAME_1>"
    assert m.unmask(masked) == text


def test_masker_with_terms_is_idempotent():
    m = Masker(terms=Terms(names=["Zorblax"]))
    once = m.mask("Zorblax и 10.0.0.1")
    assert m.mask(once) == once


def test_names_category_can_be_switched_off():
    m = Masker(categories={"secrets", "personal", "infrastructure"}, terms=Terms(names=["Zorblax"]))
    assert m.mask("Zorblax") == "Zorblax"


def test_terms_repr_has_no_words():
    assert "Zorblax" not in repr(Terms(names=["Zorblax"], people=["Иванов Иван"]))
    assert "Zorblax" not in repr(Masker(terms=Terms(names=["Zorblax"])))


# ---- загрузка файла ----

def test_load_valid_file(tmp_path):
    terms = load_terms(write(tmp_path, "names:\n  - Zorblax\npeople:\n  - Иванов Иван\n"))
    assert found("Zorblax Иванов Иван", terms) == [("NAME", "Zorblax"), ("PERSON", "Иванов Иван")]


def test_missing_file_is_empty_dictionary(tmp_path):
    assert load_terms(tmp_path / "nope.yaml").is_empty


def test_empty_file_is_empty_dictionary(tmp_path):
    assert load_terms(write(tmp_path, "")).is_empty


def test_typo_in_key_is_error_not_silent_no_protection(tmp_path):
    with pytest.raises(MaskingError, match="неизвестных ключей"):
        load_terms(write(tmp_path, "nmaes:\n  - Zorblax\n"))


def test_too_short_term_is_error_without_leaking_it(tmp_path):
    with pytest.raises(MaskingError) as e:
        load_terms(write(tmp_path, "names:\n  - Zq\n"))
    assert "names[1]" in str(e.value) and "Zq" not in str(e.value)


@pytest.mark.parametrize("body", ["names: Zorblax\n", "names:\n  - 123\n", "- просто список\n"])
def test_wrong_structure_is_error(tmp_path, body):
    with pytest.raises(MaskingError):
        load_terms(write(tmp_path, body))


def test_broken_yaml_is_error_without_content(tmp_path):
    with pytest.raises(MaskingError) as e:
        load_terms(write(tmp_path, "names: [СекретноеИмя\n"))
    assert "СекретноеИмя" not in str(e.value)
    assert e.value.__suppress_context__


# ---- файлы репозитория ----

def test_example_file_is_valid_and_not_empty():
    terms = load_terms(REPO / "masking.local.example.yaml")
    assert not terms.is_empty


def test_local_dictionary_is_gitignored_and_example_is_not():
    ignored = (REPO / ".gitignore").read_text(encoding="utf-8").split()
    assert "masking.local.yaml" in ignored
    assert "masking.local.example.yaml" not in ignored
