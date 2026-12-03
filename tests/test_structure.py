"""Структура IaC без значений (spec 007, ADR 0019). Все «секреты» здесь вымышленные метки-канарейки."""
import pytest
import yaml

from architect.core.structure import MAX_INPUT_CHARS, StructureError, compose_structure

CANARY = "Zq9Canary"

LEAKY = f"""
# комментарий {CANARY}01
x-common: &common
  restart: {CANARY}02
  environment:
    SHARED_NAME: {CANARY}03
services:
  backend:
    <<: *common
    build:
      context: ./backend
      dockerfile: Dockerfile.prod
      args:
        TOKEN: {CANARY}04
    image: registry.example.org/app:${{TAG:-{CANARY}05}}
    command: run --password {CANARY}06
    entrypoint: ["sh", "-c", "{CANARY}07"]
    labels:
      note: {CANARY}08
    healthcheck:
      test: curl {CANARY}09
    ports:
      - "${{PORT:-8080}}:8080"
      - "{CANARY}10 not a port"
    depends_on:
      db:
        condition: service_healthy
    environment:
      DB_URL: jdbc:postgresql://db:5432/app?password={CANARY}11
      DB_PASS: {CANARY}12, {CANARY}13
      SMTP_AUTH: |
        {CANARY}14
      NESTED: ${{A:-${{B:-{CANARY}15}}}}
    volumes:
      - data:/var/lib/data
      - /home/{CANARY}16:/mnt
    secrets:
      - source: api_key
        target: {CANARY}17
  db:
    image: postgres:16
    environment:
      - POSTGRES_PASSWORD={CANARY}18
      - POSTGRES_USER
      - "{CANARY}19 with spaces"
      - BROKEN: {CANARY}20
volumes:
  data:
    driver_opts:
      o: {CANARY}21
secrets:
  api_key:
    file: ./{CANARY}22
"""


def parsed(text, **kwargs):
    return yaml.safe_load(compose_structure(text, **kwargs))


def test_no_disallowed_value_reaches_the_output():
    out = compose_structure(LEAKY)
    assert CANARY not in out, [line for line in out.splitlines() if CANARY in line]


def test_services_dependencies_and_variable_names_are_kept():
    result = parsed(LEAKY)
    backend, db = result["services"]["backend"], result["services"]["db"]
    assert backend["build"] == {"context": "./backend", "dockerfile": "Dockerfile.prod"}
    assert backend["image"] == "registry.example.org/app:${TAG}"
    assert backend["ports"] == ["${PORT}:8080"]
    assert backend["depends_on"] == ["db"]
    assert backend["environment"] == ["DB_URL", "DB_PASS", "SMTP_AUTH", "NESTED"]
    assert backend["volumes"] == ["data"] and backend["secrets"] == ["api_key"]
    assert db == {"image": "postgres:16", "environment": ["POSTGRES_PASSWORD", "POSTGRES_USER"]}
    assert result["volumes"] == ["data"] and result["secrets"] == ["api_key"]


def test_hints_are_computed_from_hidden_values():
    backend = parsed(LEAKY)["services"]["backend"]
    assert backend["refers_to"] == ["db"] and backend["schemes"] == ["jdbc:postgresql"]


@pytest.mark.parametrize("variable, value, refers", [
    ("DB_HOST", "db", True),
    ("ADDRESS", "db:5432", True),
    ("TARGET", "${X:-redis://db:6379}", True),
    ("POSTGRES_DB", "db", False),          # имя базы, а не адрес сервиса
    ("NOTE", "my-db-notes", False),
])
def test_refers_to_only_for_address_like_values(variable, value, refers):
    text = f'services:\n  app:\n    environment:\n      {variable}: "{value}"\n  db:\n    image: postgres\n'
    assert ("refers_to" in parsed(text)["services"]["app"]) is refers


def test_unknown_scheme_is_not_echoed():
    text = f"services:\n  app:\n    environment:\n      A_URL: {CANARY}://host\n"
    assert CANARY not in compose_structure(text)


def test_omitted_sections_are_named():
    result = parsed(LEAKY)
    assert {"command", "entrypoint", "healthcheck", "labels", "restart", "x-common"} <= set(result["omitted"])


@pytest.mark.parametrize("field", [
    f"image: https://user:{CANARY}@registry.example.org/app",
    f"build: https://{CANARY}@git.example.org/repo.git",
    f"build: https://git.example.org/repo.git?token={CANARY}",
    f"image: user:{CANARY}@registry.example.org/app",
])
def test_credentials_inside_allowed_fields_are_hidden_even_with_masking_off(field):
    out = compose_structure(f"services:\n  app:\n    {field}\n", categories=())
    assert CANARY not in out


def test_image_digest_is_not_mistaken_for_credentials():
    image = "postgres@sha256:" + "a" * 64
    assert parsed(f"services:\n  db:\n    image: {image}\n")["services"]["db"]["image"] == image


def test_configured_categories_apply_to_allowed_fields():
    text = "services:\n  app:\n    image: registry.corp.local/app\n"
    assert "registry.corp.local" not in compose_structure(text)
    assert "registry.corp.local" in compose_structure(text, categories=())


def test_ports_keep_their_text_and_long_syntax():
    text = "services:\n  a:\n    ports:\n      - 22:22\n      - target: 80\n        published: 8080\n        mode: host\n"
    assert parsed(text)["services"]["a"]["ports"] == ["22:22", "8080:80"]


@pytest.mark.parametrize("text", [
    f"services:\n  a: [unclosed {CANARY}\n",
    f"services:\n  a:\n    image: !custom {CANARY}\n",
    f"just a string {CANARY}",
    f"other: {CANARY}\n",
    f"services: {{}}\n---\nservices:\n  {CANARY}: 1\n",
])
def test_unreadable_files_are_refused_without_content(text):
    with pytest.raises(StructureError) as error:
        compose_structure(text)
    assert CANARY not in str(error.value) and error.value.__cause__ is None


@pytest.mark.parametrize("text", [
    f"services:\n  a:\n    volumes: [[{CANARY}], 5, {{source: [{CANARY}]}}]\nvolumes:\n  - {{x: {CANARY}}}\n",
    f"services:\n  a:\n    depends_on: [{{x: {CANARY}}}]\n    env_file: {{path: [{CANARY}]}}\n    secrets: [{{source: {{k: {CANARY}}}}}]\n",
    f"services:\n  a: {CANARY}\n  ? [b, c]\n  : 1\n",
    "services:\n  a:\n    environment:\n      X_URL: '" + "${A:-" * 3000 + CANARY + "}" * 3000 + "'\n",
])
def test_odd_shapes_never_leak(text):
    try:
        out = compose_structure(text)
    except StructureError as error:
        out = str(error)
    assert CANARY not in out


def test_too_large_input_is_refused():
    with pytest.raises(StructureError, match="большой"):
        compose_structure("services: {}\n#" + "x" * MAX_INPUT_CHARS)
