"""Структура конфигов приложения и .env: только названия ключей (spec 007, задача 3). «Секреты» — метки-канарейки."""
import pytest
import yaml

from architect.core.structure import (MAX_INPUT_CHARS, StructureError, config_yaml_structure, env_structure,
                                      properties_structure)

CANARY = "Zq9Canary"

YAML = f"""# комментарий {CANARY}01
spring:
  datasource:
    url: jdbc:postgresql://db.example.org:5432/app?password={CANARY}02
    password: {CANARY}03
  security:
    credentials: {{{CANARY}04}}
  banner: |
    {CANARY}05: это текст, а не ключ
    other: {CANARY}06
  glued:
    no-space:{CANARY}07
  flow: {{{CANARY}08:{CANARY}09}}
app:
  api-token:
    {CANARY}10: x
  hosts:
    - {CANARY}11
    - name: {CANARY}12
      port: 8080
  tokens-by-user:
    {CANARY}13: x
  keys:
    aB3dE6gH9jK2mN5pQ8sT1vW4: user
  url: ${{APP_URL:https://{CANARY}14.example.org}}
---
spring:
  config:
    activate:
      on-profile: {CANARY}15
server.port: 80
"""

PROPERTIES = f"""# comment {CANARY}01 \\
! another {CANARY}02
spring.datasource.url=jdbc:h2:file:/home/{CANARY}03/db
spring.datasource.password = {CANARY}04
multi.line={CANARY}05, \\
    {CANARY}06=not-a-key, \\
# {CANARY}07=still-value
cache.type: redis
{CANARY}08 value-without-separator-sign
broker.url=${{BROKER:amqp://user:{CANARY}09@mq}}
"""

ENV = f"""# {CANARY}01
export DB_PASSWORD={CANARY}02
SMTP_AUTH = "{CANARY}03
{CANARY}04=inside quotes
end"
CERT='line
{CANARY}05=also inside'  # {CANARY}06
LONG={CANARY}07 \\
{CANARY}08=continued
REDIS_URL=redis://:{CANARY}09@cache:6379
EMPTY=
"""


def test_yaml_gives_keys_only():
    out = config_yaml_structure(YAML)
    assert CANARY not in out, [line for line in out.splitlines() if CANARY in line]
    first, second = yaml.safe_load(out)["documents"]
    assert {"spring.datasource.url", "spring.datasource.password", "spring.security.credentials",
            "spring.banner", "app.api-token", "app.hosts.name", "app.hosts.port", "app.url"} <= set(first["keys"])
    assert not any("aB3dE6gH9jK2mN5pQ8sT1vW4" in key for key in first["keys"]) and first["skipped"] >= 1
    assert first["schemes"] == {"spring.datasource.url": "jdbc:postgresql", "app.url": "https"}
    assert second == {"keys": ["spring.config.activate.on-profile", "server.port"]}


def test_properties_give_keys_only():
    out = properties_structure(PROPERTIES)
    assert CANARY not in out, [line for line in out.splitlines() if CANARY in line]
    result = yaml.safe_load(out)
    assert result["keys"] == ["spring.datasource.url", "spring.datasource.password", "multi.line", "cache.type",
                              "broker.url"]
    assert result["schemes"] == {"spring.datasource.url": "jdbc:h2", "broker.url": "amqp"}
    assert result["skipped"] == 1


def test_env_gives_names_only():
    out = env_structure(ENV)
    assert CANARY not in out, [line for line in out.splitlines() if CANARY in line]
    result = yaml.safe_load(out)
    assert result["keys"] == ["DB_PASSWORD", "SMTP_AUTH", "CERT", "LONG", "REDIS_URL", "EMPTY"]
    assert result["schemes"] == {"REDIS_URL": "redis"}


@pytest.mark.parametrize("parse, text", [
    (config_yaml_structure, f"a: [unclosed {CANARY}\n"),
    (config_yaml_structure, f"version: @{CANARY}@\n"),
    (config_yaml_structure, f"{CANARY}\n"),                                       # не словарь
    (config_yaml_structure, f"a: &a\n  {CANARY}: *a\n"),                           # ссылка на себя
    (properties_structure, f"a=x \\ \n{CANARY}=y\n"),                              # пробел после \ рвёт продолжение
    (properties_structure, f"k=-----BEGIN PRIVATE KEY-----\n{CANARY}==\n"),
    (env_structure, f'A="{CANARY}\n'),                                             # незакрытая кавычка
    (env_structure, f'A="x" {CANARY}\n'),
    (env_structure, f"A={{\n  {CANARY}\n}}\n"),                                    # непонятная строка
    (env_structure, f"KEY=-----BEGIN RSA PRIVATE KEY-----\n{CANARY}=\n"),
])
def test_anything_unclear_is_refused_without_content(parse, text):
    with pytest.raises(StructureError) as error:
        parse(text)
    assert CANARY not in str(error.value) and error.value.__cause__ is None


def test_alias_bomb_is_refused():
    text = "a0: &a0 [x, x, x, x, x, x, x, x, x, x]\n"
    for level in range(1, 8):
        text += f"a{level}: &a{level} [" + ", ".join([f"*a{level - 1}"] * 10) + "]\n"
    with pytest.raises(StructureError):
        config_yaml_structure(text)


@pytest.mark.parametrize("parse", [config_yaml_structure, properties_structure, env_structure])
def test_too_large_config_is_refused(parse):
    with pytest.raises(StructureError, match="большой"):
        parse("#" + "x" * MAX_INPUT_CHARS)


def test_secret_looking_key_names_are_masked_even_with_masking_off():
    out = config_yaml_structure(f"keys:\n  sk-{'a1' * 15}: x\n", categories=())
    assert "a1a1a1" not in out


@pytest.mark.parametrize("name", ["signing-key", "signingKey", "encryption_key", "passphrase"])
def test_nothing_is_shown_under_the_names_added_by_spec_008(name):
    result = config_yaml_structure(f"app:\n  {name}: {{Zq9hidden: 1}}\n  other: {{shown: 1}}\n")
    assert "Zq9hidden" not in str(result) and "app.other.shown" in str(result)
