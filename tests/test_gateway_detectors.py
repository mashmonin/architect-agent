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


# ---- ложные срабатывания на коде: ссылка на секрет — не секрет (найдено при проверке истории, spec 003 D4) ----

@pytest.mark.parametrize("text", [
    "api_key=None", "api_key = None", "token: null", "password = false", "secret: nil",
    "api_key=api_key", "self.token = token", "password = password", "SECRET_KEY = secret_key",
    'api_key = os.environ.get("ZAI_API_KEY", "")',
    "GH_TOKEN=os.environ.get('GH_TOKEN', '')",
    "token = request.headers[\"Authorization\"]",
    "password = getpass.getpass()", "secret = self.secret", "password = config.db.password",
    ': "${GH_TOKEN:?GH_TOKEN не задан}"', 'export X="${API_KEY:-по умолчанию}"',
    'password: "${DB_PASSWORD}"', "token = tokens[0]",
    '_PRIORITY = {"SECRET": 0, "URL": 1}', '"token": "{}:{}".format(i, d)', 'password = "%s" % pwd',
    'token = "ZAI_API_KEY"', 'api_key = "GH_TOKEN"',               # имя переменной окружения, не значение
    "см. masking.local.yaml и architect.local.yaml",               # имена файлов — не внутренние хосты
])
def test_references_to_secrets_are_not_secrets(text):
    assert found(text) == [], text


@pytest.mark.parametrize("text, expected", [
    ("DB_PASSWORD=hunter2", [("SECRET", "hunter2")]),
    ("password: changeme", [("SECRET", "changeme")]),               # слово без цифр в config-стиле — всё равно секрет
    ('api_key = "sk_live_abc123def456"', [("SECRET", "sk_live_abc123def456")]),
    ('{"password": "p4ss"}', [("SECRET", "p4ss")]),
    ("token = abc123XYZ789", [("SECRET", "abc123XYZ789")]),
    ("PIN password=123456", [("SECRET", "123456")]),                # цифровой пароль — секрет; отбрасываем только 0/1/…/99
    ("auth-service.svc.internal", [("HOST", "auth-service.svc.internal")]),   # настоящий внутренний хост находится
])
def test_real_literals_are_still_found(text, expected):
    assert found(text) == expected


# ---- режим кода: в коде литерал всегда в кавычках ----

def test_in_code_files_unquoted_values_are_not_searched_but_quoted_literals_are():
    assert found("password = hunter2", code=True) == []
    assert found("DB_PASSWORD=hunter2", code=True) == []
    assert found('password = "hunter2"', code=True) == [("SECRET", "hunter2")]


def test_token_formats_are_found_in_code_too():
    assert [k for k, _ in found("key = sk-abcdefghijklmnopqrstuvwx1234", code=True)] == ["SECRET"]
    assert [k for k, _ in found("AKIAABCDEFGHIJKLMNOP", code=True)] == ["SECRET"]


def test_code_suffixes_are_recognised():
    from architect.core.gateway import is_code_file
    for name in ("a.py", "main.go", "app.ts", "X.java", "run.rs", "lib.c"):
        assert is_code_file(name), name
    for name in (".env", "settings.yaml", "a.json", "run.sh", "notes.md", "model.dsl", "Makefile", "id_rsa"):
        assert not is_code_file(name), name


def test_a_constant_that_is_just_the_name_of_a_secret_kind_is_not_a_secret():
    assert found('integrationAuthTypePassword = "password"') == []
    assert found('AuthTypeToken = "token"') == []
    assert found('kind = "api_key", secret = "Sup3rS3cretX"') == [("SECRET", "Sup3rS3cretX")]   # а настоящее значение рядом находится


# ---- имя пакета — не хост (spec 009: ложная тревога в build.gradle) ----

@pytest.mark.parametrize("text", [
    "def isWindows = org.gradle.internal.os.OperatingSystem.current().isWindows()",
    "import com.sun.internal.misc.Unsafe;",
    "package com.example.internal",
    "import org.springframework.core.internal.*;",
    "import io.netty.util.internal.StringUtil;",
    "scala.reflect.internal.util.Position",
])
def test_a_package_name_is_not_a_host(text):
    assert found(text) == [], text


@pytest.mark.parametrize("text, expected", [
    ("db.internal", "db.internal"),
    ("auth-service.svc.internal", "auth-service.svc.internal"),
    ("see db.corp.", "db.corp"),
    ("nexus.corp:8081", "nexus.corp"),
    ("git.company.local/repo", "git.company.local"),
    ("vault.corp.company.ru", "vault.corp"),                      # обычный адрес компании: после .corp идут ещё части
    ("api.internal.zorblax.example", "api.internal"),
    ("com.internal", "com.internal"),                             # две части — это не пакет
    ("db.internal.Далее по тексту", "db.internal"),
])
def test_real_internal_hosts_are_still_found(text, expected):
    assert found(text) == [("HOST", expected)]
