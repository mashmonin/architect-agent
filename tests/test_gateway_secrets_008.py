"""Пробелы детектора секретов (spec 008). Все значения вымышленные."""
import pytest

from architect.core.gateway import Masker, find


def secrets(text, **mode):
    return [text[m.start:m.end] for m in find(text, {"secrets"}, **mode)]


# ---- A. значение скрывается целиком ----

@pytest.mark.parametrize("text, expected", [
    ("password: Fk9Q,tail", "Fk9Q,tail"),
    ("password: Fk9Q tail more", "Fk9Q tail more"),
    ("  password: Fk9Q;tail}x]", "Fk9Q;tail}x]"),
    ("  - password: Fk9Q tail", "Fk9Q tail"),
    ("export DB_PASSWORD=Fk9Q tail", "Fk9Q tail"),
    ("spring.datasource.password=Fk9Q,tail", "Fk9Q,tail"),
    ('password: Fk9Q"tail', 'Fk9Q"tail'),
    ("password: Fk9Q#tail", "Fk9Q#tail"),                    # без пробела перед # это часть значения
    ('password: "Fk9Q\'tail"', "Fk9Q'tail"),
    ("password: 'Fk9Q\"tail'", 'Fk9Q"tail'),
    ('password: "Fk9Q\\"tail"', 'Fk9Q\\"tail'),
    ("password: 'Fk9Q''tail'", "Fk9Q''tail"),                # удвоенная кавычка YAML
    ("password: 'Fk9Qtail\\'", "Fk9Qtail\\"),                # а здесь обратная косая — часть значения
])
def test_the_whole_value_is_hidden(text, expected):
    assert secrets(text) == [expected]


@pytest.mark.parametrize("text, kept", [
    ("password: Fk9Q tail  # комментарий", "  # комментарий"),
    ("password: Fk9Q\r\nuser: app", "\r\nuser: app"),
    ("password: Fk9Q   \nuser: app", "   \nuser: app"),
    ('password: "Fk9Q", user: "app"', '", user: "app"'),
])
def test_what_follows_the_value_stays(text, kept):
    masked = Masker({"secrets"}).mask(text)
    assert "Fk9Q" not in masked and "tail" not in masked and masked.endswith(kept)


@pytest.mark.parametrize("text, expected", [
    ("{password: Fk9Q, user: app}", "Fk9Q"),                 # ключ не в начале строки — как раньше
    ("PIN password=123456 user=app", "123456"),
    ("ENV DB_PASSWORD=Fk9Q OTHER=1", "Fk9Q"),
    ("--password=Fk9Q --user app", "Fk9Q"),                  # флаг команды — не строка «ключ — значение»
])
def test_outside_a_key_value_line_the_value_is_one_word(text, expected):
    assert secrets(text) == [expected]


@pytest.mark.parametrize("text", [
    "password: ${DB_PASSWORD} tail",
    "password: <SECRET_1> tail",
    "password: true and more",
    "password: os.environ.get('X') or ''",
    "password: |",                                           # пустой блок: значения нет
    "password: >-\nuser: app",
    "password: |\n  ${DB_PASSWORD}\nuser: app",
    "password: |\n  <SECRET_1>\nuser: app",
])
def test_not_a_secret(text):
    assert secrets(text) == []


def test_code_and_dsl_keep_the_old_behaviour():
    assert secrets("password = hunter2 + tail", code=True) == []
    assert secrets('password = "hunter2" + tail', code=True) == ["hunter2"]
    assert secrets('password=Fk9Q tail', dsl=True) == ["Fk9Q"]


# ---- блок YAML ----

@pytest.mark.parametrize("header", ["|", ">", "|-", ">+", "|2", "| # комментарий"])
def test_yaml_block_is_one_secret(header):
    text = f"app:\n  password: {header}\n    Fk9Q first\n\n    second tail\n  user: app\n"
    assert secrets(text) == ["Fk9Q first\n\n    second tail"]


def test_yaml_block_in_a_list_item_ends_at_the_key_column():
    text = "- password: |\n    Fk9Q\n  user: app\n"
    assert secrets(text) == ["Fk9Q"]


def test_yaml_block_at_the_end_of_a_file_and_with_windows_line_ends():
    assert secrets("password: |\r\n  Fk9Q\r\n  tail\r\n") == ["Fk9Q\r\n  tail"]
    assert secrets("password: |\n  Fk9Q") == ["Fk9Q"]


def test_a_block_under_an_ordinary_key_is_left_alone():
    assert secrets("script: |\n  echo hello\n") == []


@pytest.mark.parametrize("text", [
    "password: Fk9Q tail # c\n",
    "app:\n  password: |\n    Fk9Q\n    tail\n  user: app\n",
    'password: "Fk9Q\'tail"\n',
])
def test_masking_is_reversible_and_idempotent(text):
    masker = Masker({"secrets"})
    masked = masker.mask(text)
    assert "Fk9Q" not in masked and masker.mask(masked) == masked and masker.unmask(masked) == text


def test_the_price_of_the_rule_the_rest_of_the_line_is_swallowed():
    """ADR 0020: всё после «password=» в начале строки считается значением — даже если это обычный текст."""
    masker = Masker()
    assert masker.mask("password=Fk9Q mail ivan@x.ru\nmail ivan@x.ru") == "password=<SECRET_1>\nmail <EMAIL_1>"


# ---- B. имена ----

@pytest.mark.parametrize("name", [
    "DB_PASS", "db.pass", "smtp-pass", "spring.mail.pass", "PASSPHRASE", "gpg_passphrase",
    "SIGNING_KEY", "signing-key", "app.signingKey", "ENCRYPTION_KEY", "encryption-key", "encryptionkey",
])
def test_new_names_are_recognised(name):
    assert secrets(f"{name}=Fk9Q tail") == ["Fk9Q tail"]
    assert secrets(f'{name} = "Fk9Qtail"', code=True) == ["Fk9Qtail"]


@pytest.mark.parametrize("text", [
    "compass: north",
    "bypass: Fk9Q",
    "pass: Fk9Q",                                            # голое pass не добавлялось
    "tests_passed: Fk9Q",
    "db_passes=Fk9Q",
    "SMTP_AUTH=Fk9Q",                                        # решение пользователя: неоднозначные имена не берём
    "PRIMARY_KEY=id_column",
    "CACHE_KEY=Fk9Q",
    "SIGNING_KEY_ID=Fk9Q",
    "second_pass: true",
    "db_pass: ${DB_PASS}",
    "db_pass = db_pass",
    'kind = "passphrase"',
    'name = "signing_key"',
])
def test_similar_names_are_left_alone(text):
    assert secrets(text) == []


def test_a_constant_naming_the_new_kinds_is_not_a_secret():
    assert secrets('AuthTypePassphrase = "passphrase"', code=True) == []
    assert secrets('signing_key = "signing_key"', code=True) == []


def test_a_new_name_works_in_a_yaml_block_and_in_dsl():
    assert secrets("signing_key: |\n  Fk9Q\n") == ["Fk9Q"]
    assert secrets('"passphrase" "Fk9Qtail"', dsl=True) == ["Fk9Qtail"]
