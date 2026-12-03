"""Пробелы детектора секретов (spec 008). Все значения вымышленные."""
import base64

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


# ---- C. особые записи ----

def basic(text):
    return base64.b64encode(text.encode()).decode()


@pytest.mark.parametrize("text", [
    "password: ${DB_PASSWORD:Fk9Qtail}",                     # Spring
    'password: "${DB:Fk9Qtail}"',                            # секретный ключ строки, имя переменной обычное
    "url: ${DB_PASSWORD:Fk9Qtail}",                          # секретное имя переменной, ключ обычный
    "POSTGRES_PASSWORD: ${PW:-Fk9Qtail}",                    # shell и compose
    "- DB_PASSWORD=${X:-Fk9Qtail}",
    "echo ${API_TOKEN:=Fk9Qtail}",
])
def test_default_value_is_hidden_and_the_variable_name_stays(text):
    assert secrets(text) == ["Fk9Qtail"]


def test_default_value_in_code_is_found_too():
    assert secrets('@Value("${db.password:Fk9Qtail}")', code=True) == ["Fk9Qtail"]


@pytest.mark.parametrize("text", [
    "password: ${DB_PASSWORD}",
    "password: ${DB_PASSWORD:}",
    "password: ${DB_PASSWORD:-}",
    "password: ${DB_PASSWORD:?not set}",
    "password: ${DB_PASSWORD:+Fk9Q}",
    "password: ${DB_PASSWORD:${OTHER}}",
    "password: ${DB_PASSWORD:-$OTHER}",
    "password: ${DB_PASSWORD:null}",
    'export X="${API_KEY:-по умолчанию}"',
    "echo ${TOKEN:0:8}",                                     # подстрока в shell
    "url: ${DB_URL:Fk9Q}",
    "name: ${TOKEN_URL:Fk9Q}",
])
def test_defaults_that_are_not_secrets(text):
    assert secrets(text) == []


@pytest.mark.parametrize("text", [
    "<password>Fk9Qtail</password>",
    "<db.password>Fk9Qtail</db.password>",
    '<secret type="plain"> Fk9Qtail </secret>',
])
def test_xml_element(text):
    assert secrets(text) == ["Fk9Qtail"]


@pytest.mark.parametrize("text", [
    "<password>${env.PASS}</password>", "<password></password>", "<password>  </password>", "<token>null</token>",
    "<password><SECRET_1></password>", "<username>Fk9Q</username>", "<password>Fk9Q</username>",
    "<passwordPolicy>Fk9Q</passwordPolicy>",
])
def test_xml_that_is_not_a_secret(text):
    assert secrets(text) == []


@pytest.mark.parametrize("text, expected", [
    ("login --password Fk9Qtail --user app", "Fk9Qtail"),
    ("login --db-password\tFk9Q,tail", "Fk9Q,tail"),
    ('login --token "Fk9Q tail"', "Fk9Q tail"),
    ("login --client-secret 'Fk9Qtail'", "Fk9Qtail"),
    ("login --password=Fk9Qtail", "Fk9Qtail"),
])
def test_command_flag(text, expected):
    assert secrets(text) == [expected]


@pytest.mark.parametrize("text", [
    "login --password $PASS", "login --password ${PASS}", 'login --password "$PASS"', "login --password <SECRET_1>",
    "login --password --user app", "login --token TOKEN_FILE", "флаг --password обязателен",
    "the --password flag is required", "pass --token, then run", "see --password option.",
    "build --secret id=npm,src=.npmrc", "ssh --private-key /home/app/key1", "run --credentials ~/c1.json",
    "run --key-file ./token1", "docker login --password-stdin app1", '"--token", help="api2"',
])
def test_command_flag_that_is_not_a_secret(text):
    assert secrets(text) == [], text


@pytest.mark.parametrize("text", [
    "curl -u admin:Fk9Qtail https://example.org",
    "curl -su admin:Fk9Qtail https://example.org",
    "curl -uadmin:Fk9Qtail https://example.org",
    "curl --user admin:Fk9Qtail https://example.org",
    'curl "https://example.org/?a=1&b=2" -u "admin:Fk9Qtail"',
    "curl -X POST \\\n  -u admin:Fk9Qtail \\\n  https://example.org",
])
def test_curl_user_password_only_the_password_is_hidden(text):
    assert secrets(text) == ["Fk9Qtail"]


@pytest.mark.parametrize("text", [
    "curl -u admin https://example.org", "curl -u admin:$PASS x", "curl -u admin:${PASS} x",
    "curl --user-agent app:1 x", "sort -u a:b", "curl x | sort -u -k a:b", "docker run -u 1000:1000 app",
])
def test_not_a_curl_password(text):
    assert secrets(text) == [], text


@pytest.mark.parametrize("template", [
    "Authorization: Basic {}", '"Authorization": "Basic {}"', "authorization=basic {}",
    'curl -H "Authorization: Basic {}" x',
])
def test_basic_authorization(template):
    token = basic("app:Fk9Qtail")
    assert secrets(template.format(token)) == [token]
    assert secrets(template.format(token.rstrip("="))) == [token.rstrip("=")]


@pytest.mark.parametrize("text", [
    "Authorization: Basic authentication", "Authorization: Basic <SECRET_1>", "Authorization: Basic ${TOKEN}",
    "Basic " + basic("app:Fk9Qtail"),                        # без слова Authorization не ищем
    "Authorization: Basic " + basic("no colon here"),
])
def test_not_basic_authorization(text):
    assert secrets(text) == [], text


@pytest.mark.parametrize("text", ["<password>x</password>", "login --password Fk9Qtail", "return <Password>Fk9Q1</Password>"])
def test_xml_and_flags_are_not_searched_in_code(text):
    assert secrets(text, code=True) == []


@pytest.mark.parametrize("text", [
    "password: ${DB:Fk9Qtail}\n", "<password>Fk9Qtail</password>\n", "login --password Fk9Qtail\n",
    "curl -u admin:Fk9Qtail x\n", "Authorization: Basic " + basic("app:Fk9Qtail") + "\n",
])
def test_special_forms_mask_and_unmask(text):
    masker = Masker({"secrets"})
    masked = masker.mask(text)
    assert "<SECRET_1>" in masked and masker.mask(masked) == masked and masker.unmask(masked) == text


@pytest.mark.parametrize("text", [
    "| XML `<password>значение</password>` | не найдено |",
    "| `--password значение`, `curl -u имя:значение` |",
    "флаг через пробел (`--password qwerty`) не находится",
    "<password>пароль</password>",
    "curl -u пользователь:пароль https://example.org",
])
def test_placeholder_words_in_documentation_are_not_secrets(text):
    assert secrets(text) == [], text


@pytest.mark.parametrize("text", ['on_pass: "next"', "on_pass: next", "steps.on-pass=allow"])
def test_on_pass_is_a_pipeline_transition_not_a_password(text):
    assert secrets(text) == [] and secrets(text, code=True) == []


@pytest.mark.parametrize("name", ["session_pass", "admin_on_call_pass", "carbon.pass"])
def test_other_names_with_on_inside_are_still_recognised(name):
    assert secrets(f"{name}=Fk9Q") == ["Fk9Q"]


def test_curl_password_is_found_however_far_from_the_word_curl():
    assert secrets("curl " + "-H x " * 2000 + "-u admin:Fk9Qtail x") == ["Fk9Qtail"]


@pytest.mark.parametrize("text, expected", [
    ("curl x | grep y\ncurl -u admin:Fk9Qtail x", ["Fk9Qtail"]),
    ("curl x\nsort -u a:b", []),
    ("<password>  Fk9Q tail  </password>", ["Fk9Q tail"]),
    ("url: ${DB_PASSWORD:Fk9Q${X}", []),
])
def test_edges_of_the_linear_rules(text, expected):
    assert secrets(text) == expected


# ---- приватные ключи: переписаны на один проход, находится то же, что раньше ----

def pem(word, kind=""):
    return f"-----{word} {kind}PRIVATE KEY-----"      # собирается здесь, чтобы в файле не было похожего на ключ блока


@pytest.mark.parametrize("kind", ["", "RSA ", "OPENSSH ", "ENCRYPTED "])
def test_private_key_block_is_one_secret(kind):
    block = f"{pem('BEGIN', kind)}\nFk9Qtail\n{pem('END', kind)}"
    assert secrets(f"a\n{block}\nb") == [block]


def test_two_private_keys_and_an_unclosed_one():
    one, two = f"{pem('BEGIN')}\nA\n{pem('END')}", f"{pem('BEGIN', 'RSA ')}\nB\n{pem('END', 'RSA ')}"
    assert secrets(f"{one}\ntext\n{two}\n{pem('BEGIN')}\nC") == [one, two]


def test_the_first_begin_wins_and_a_lone_end_is_nothing():
    block = f"{pem('BEGIN')}\n{pem('BEGIN')}\nA\n{pem('END')}"
    assert secrets(f"{pem('END')}\n{block}") == [block]
    assert secrets(pem("END")) == [] and secrets(pem("BEGIN")) == []


# ---- пустая настройка не захватывает следующую строку (ложная тревога на ручной проверке) ----

@pytest.mark.parametrize("text", [
    "app.password=\njava-options=-Dfoo=bar",
    "DB_PASSWORD=\nDB_USER=admin",
    "DB_PASSWORD=\r\nDB_USER=admin",
    "password:\nuser: app",
    "app:\n  password:\n  user: app",
    "- password:\n  user: app",                               # соседний ключ в элементе списка
    "    password:\n  user: app",
    "password=\n\n\nuser=app",
])
@pytest.mark.parametrize("code", [False, True])
def test_an_empty_setting_does_not_take_the_next_line(text, code):
    assert secrets(text, code=code) == []


@pytest.mark.parametrize("text", [
    "password:\n  Fk9Qtail",
    "app:\n  password:\n    Fk9Qtail\n",
    "- password:\n    Fk9Qtail",
    '{\n  "password":\n    "Fk9Qtail"\n}',
])
def test_a_value_moved_to_an_indented_line_is_still_found(text):
    assert secrets(text) == ["Fk9Qtail"]


@pytest.mark.parametrize("text", [
    "DB_PASSWORD=\nAPI_TOKEN=Fk9Qtail",
    "password:\ntoken: Fk9Qtail",
    "password=\npassword=\nsecret=Fk9Qtail",
])
def test_a_secret_right_after_an_empty_setting_is_found(text):
    assert secrets(text) == ["Fk9Qtail"]


# ---- .netrc (spec 009) ----

@pytest.mark.parametrize("text", [
    "machine api.example.org login app password Fk9Qtail",
    "  machine api.example.org login app password Fk9Qtail  \n",
    "machine api.example.org\n  login app\n  password Fk9Qtail\n",
    "machine api.example.org\r\nlogin app\r\npassword Fk9Qtail\r\n",
    "default login anonymous password Fk9Qtail",
    "machine a.example.org login app password Fk9Qtail account x",
])
def test_netrc_password(text):
    assert secrets(text) == ["Fk9Qtail"]


def test_netrc_with_several_machines():
    text = ("machine a.example.org login app password Fk9Qa machine b.example.org login app password Fk9Qb\n"
            "machine c.example.org login app password Fk9Qc\n")
    assert secrets(text) == ["Fk9Qa", "Fk9Qb", "Fk9Qc"]


@pytest.mark.parametrize("text", [
    "default login and password are shown on the screen",    # проза: за значением идёт обычный текст
    "Use the default login admin password admin",            # не в начале строки
    "machine learning login page password reset form",
    "machine a.example.org login app password $PASS",
    "machine a.example.org login app password ${PASS}",
    "machine a.example.org login app password <SECRET_1>",
    "machine имя login имя password значение",               # подсказка из документации
    "machine a.example.org login app",
    "machine a.example.org password Fk9Qtail",               # без login не распознаётся (ограничение)
])
def test_not_a_netrc_password(text):
    assert secrets(text) == [], text


def test_netrc_is_not_searched_in_code_and_masks_reversibly():
    text = "machine a.example.org\n  login app\n  password Fk9Qtail\n"
    assert secrets(text, code=True) == []
    masker = Masker({"secrets"})
    masked = masker.mask(text)
    assert "Fk9Qtail" not in masked and masker.mask(masked) == masked and masker.unmask(masked) == text
