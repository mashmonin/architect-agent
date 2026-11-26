"""Тесты детекторов чувствительных данных (spec 002, задача 1)."""
import pytest

from architect.core.gateway import ALL_CATEGORIES, find


def found(text, **kw):
    """[(вид, найденный текст)] — удобно сравнивать в тестах."""
    return [(m.kind, text[m.start:m.end]) for m in find(text, **kw)]


@pytest.mark.parametrize("text, expected", [
    # секреты: маскируется значение, а не имя поля
    ("password=Sup3rS3cret", [("SECRET", "Sup3rS3cret")]),
    ("DB_PASSWORD: hunter2", [("SECRET", "hunter2")]),
    ('"apiKey": "abc123XYZ"', [("SECRET", "abc123XYZ")]),
    ('"apiKey" "abc123XYZ"', [("SECRET", "abc123XYZ")]),
    ("access_token = tok_9f8e7d6c", [("SECRET", "tok_9f8e7d6c")]),
    ("key sk-abcdefghijklmnopqrstuvwx1234", [("SECRET", "sk-abcdefghijklmnopqrstuvwx1234")]),
    ("AKIAABCDEFGHIJKLMNOP", [("SECRET", "AKIAABCDEFGHIJKLMNOP")]),
    ("Authorization: Bearer abcdefghijklmnopqrstuvwxyz012345", [("SECRET", "Bearer abcdefghijklmnopqrstuvwxyz012345")]),
    ("postgresql://app:pa55@db.prod:5432/clinic", [("SECRET", "postgresql://app:pa55@db.prod:5432/clinic")]),
    # персональные данные
    ("пишите на ivan.petrov@zorblax.example", [("EMAIL", "ivan.petrov@zorblax.example")]),
    ("тел. +7 (495) 123-45-67", [("PHONE", "+7 (495) 123-45-67")]),
    ("звоните 8 800 555 35 35", [("PHONE", "8 800 555 35 35")]),
    ("+44 20 7946 0958", [("PHONE", "+44 20 7946 0958")]),
    # инфраструктура
    ("сервер 10.20.30.40", [("IP", "10.20.30.40")]),
    ("см. https://wiki.company.ru/page?id=1", [("URL", "https://wiki.company.ru/page?id=1")]),
    ("jdbc:postgresql://db.local:5432/clinic", [("URL", "jdbc:postgresql://db.local:5432/clinic")]),
    ("вызов auth-service.svc.internal", [("HOST", "auth-service.svc.internal")]),
])
def test_detects(text, expected):
    assert found(text) == expected


@pytest.mark.parametrize("text", [
    "версия 1.2.3",
    "Spring Boot 3.2.1, Java 17",
    "a -> b \"читает\"",                       # синтаксис DSL
    'container "API" "Spring Boot" "Java 17"',
    "дата 2026-11-26 и время 08:59:06",
    "порт 8080 и 8081",
    "число 10.5 и 3.14159",
    "!include \"domains/clinic-portal/model.dsl\"",
    "файл workspace.dsl",
    "tokenService: Spring",                    # имя не заканчивается ключевым словом
    "авторизация по токену",                   # слово в тексте, значения нет
    "password=",                               # пустое значение
    "ключ: <SECRET_1> и почта <EMAIL_2>",      # уже заглушки — идемпотентность
    "password=<SECRET_1>",
    "password=${DB_PASSWORD}",                 # переменная окружения, не значение
    "localhost 127.0.0.1 0.0.0.0",             # локальные адреса не секрет
    "ivan@localhost",                          # не почта: нет домена с точкой
    "20261126 и 12345678",                     # просто числа
])
def test_no_false_positives(text):
    assert found(text) == []


def test_url_with_credentials_is_one_secret_not_url_plus_pieces():
    text = "mongodb://root:toor@10.0.0.5:27017/admin"
    assert found(text) == [("SECRET", text)]


def test_secret_in_url_query_masks_whole_url():
    text = "https://api.example.com/v1?token=abcdef123456"
    assert found(text) == [("URL", text)]


def test_several_matches_in_order():
    text = "mail a@b.ru, ip 10.1.1.1, password=zzzz"
    assert [k for k, _ in found(text)] == ["EMAIL", "IP", "SECRET"]


def test_categories_filter():
    text = "a@b.ru 10.1.1.1 password=zzzz"
    assert [k for k, _ in found(text, categories={"personal"})] == ["EMAIL"]
    assert [k for k, _ in found(text, categories={"infrastructure"})] == ["IP"]
    assert [k for k, _ in found(text, categories={"secrets"})] == ["SECRET"]
    assert found(text, categories=set()) == []
    assert len(find(text, ALL_CATEGORIES)) == 3


def test_match_does_not_leak_value_in_repr():
    text = "password=Sup3rS3cret"
    assert "Sup3rS3cret" not in repr(find(text))
