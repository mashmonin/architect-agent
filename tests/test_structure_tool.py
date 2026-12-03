"""Инструмент read_structure в MCP-сервере (spec 007, задача 4). Сеть и LLM не нужны."""
import pytest
import yaml

from architect.core.structure import (MAX_FILE_BYTES, compose_structure, config_yaml_structure, dockerfile_structure,
                                      env_structure, parser_for, properties_structure)

from mcp_helpers import serve

CANARY = "Zq9Canary"
COMPOSE = f"""services:
  app:
    image: registry.example.org/zorblax-app:1
    environment:
      DB_PASSWORD: {CANARY}01
"""


@pytest.mark.parametrize("name, parser", [
    ("docker-compose.yml", compose_structure), ("docker-compose.prod.yaml", compose_structure),
    ("compose.yaml", compose_structure), ("Dockerfile", dockerfile_structure), ("Dockerfile.dev", dockerfile_structure),
    ("web.Dockerfile", dockerfile_structure), ("application.yml", config_yaml_structure),
    ("application-desktop.yaml", config_yaml_structure), ("application.properties", properties_structure),
    (".env", env_structure), (".env.local", env_structure), ("prod.env", env_structure),
    ("secrets.yml", None), ("id_rsa", None), ("server.pem", None), ("terraform.tfstate", None), ("main.py", None),
])
def test_file_kind_is_chosen_by_name(name, parser):
    assert parser_for(name) is parser


def call(env, path, *flags):
    with serve(env, *flags) as s:
        return s.call("read_structure", {"path": path})


@pytest.mark.parametrize("flags", [(), ("--no-remote",)])
def test_host_gets_the_structure_without_values(env, flags):
    (env.project / "docker-compose.yml").write_text(COMPOSE, encoding="utf-8")
    result = call(env, "docker-compose.yml", *flags)
    assert not result.is_error and CANARY not in result.text
    assert yaml.safe_load(result.text)["services"]["app"]["environment"] == ["DB_PASSWORD"]
    assert "best-effort" in result.text
    assert env.received() == []                                 # наружу ничего не ушло


def test_project_masking_settings_and_dictionary_apply(env):
    (env.project / "docker-compose.yml").write_text("services:\n  zorblax:\n    image: postgres\n", encoding="utf-8")
    assert "zorblax" not in call(env, "docker-compose.yml").text.lower()


def test_secrets_stay_hidden_when_masking_is_switched_off(env):
    env.write_config(masking={"categories": []})
    (env.project / "docker-compose.yml").write_text(
        f"services:\n  app:\n    image: https://u:{CANARY}@registry.example.org/a\n", encoding="utf-8")
    assert CANARY not in call(env, "docker-compose.yml").text


def test_placeholder_from_the_structure_is_not_revealed_by_validate(env):
    """У read_structure свой маскировщик: validate не подставит секрет вместо метки, пришедшей из структуры."""
    token = "sk-" + "Zq9" * 10
    (env.project / "docker-compose.yml").write_text(f"services:\n  app:\n    profiles: [{token}]\n", encoding="utf-8")
    model = env.project / "structurizr" / "domains" / "model.dsl"
    with serve(env) as s:
        shown = s.call("read_structure", {"path": "docker-compose.yml"}).text
        assert "<SECRET_1>" in shown and token not in shown
        model.write_text('        broken = person "<SECRET_1> BROKEN"\n', encoding="utf-8")
        answer = s.call("validate", {"path": "structurizr/workspace.dsl"}).text
    assert token not in answer


@pytest.mark.parametrize("path, message", [
    ("нет.env", "не найден"),
    ("../outside.env", "вне директории"),
    ("structurizr/workspace.dsl", "не поддерживается"),
])
def test_problems_are_tool_errors(env, path, message):
    (env.root / "outside.env").write_text(f"A={CANARY}\n", encoding="utf-8")
    with serve(env) as s:
        result = s.call("read_structure", {"path": path})
        assert result.is_error and message in result.text and CANARY not in result.text
        assert s.call("scan", {}).is_error is False             # сервер после ошибки жив


def test_symlink_does_not_disguise_another_file(env):
    (env.project / "server.pem").write_text(f"{CANARY}\n", encoding="utf-8")
    (env.project / ".env").symlink_to(env.project / "server.pem")
    result = call(env, ".env")
    assert result.is_error and CANARY not in result.text


@pytest.mark.parametrize("content, message", [
    (b"A=1\0", "бинарный"),
    (b"#" * (MAX_FILE_BYTES + 1), "большой"),
    (f'A="{CANARY}\n'.encode(), "кавычка"),
])
def test_unusable_files_are_refused_without_content(env, content, message):
    (env.project / ".env").write_bytes(content)
    result = call(env, ".env")
    assert result.is_error and message in result.text and CANARY not in result.text
