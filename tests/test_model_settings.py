"""Настройки на уровне модели в architect.yaml (spec 003, задача C1, ADR 0013)."""
from pathlib import Path

import pytest

from architect.cli.config import ModelSettings, load_config
from architect.core.config import DEFAULT_CONFIG, ConfigError

PROXY = 'models:\n  "gigachat-proxy/*":\n    api_base: http://localhost:8081/api/v1\n'


def cfg(tmp_path, body, head="default_model: m\n"):
    path = tmp_path / "architect.yaml"
    path.write_text(head + body, encoding="utf-8")
    return load_config(path)


# ---- какая настройка применяется к модели ----

def test_exact_name_beats_a_pattern(tmp_path):
    c = cfg(tmp_path, 'models:\n  "openrouter/*":\n    api_key_env: KEY_A\n  "openrouter/x":\n    api_key_env: KEY_B\n')
    assert c.settings_for("openrouter/x").api_key_env == "KEY_B"
    assert c.settings_for("openrouter/y").api_key_env == "KEY_A"


def test_among_patterns_the_first_in_the_file_wins(tmp_path):
    c = cfg(tmp_path, 'models:\n  "a/*":\n    timeout: 10\n  "a/b*":\n    timeout: 20\n')
    assert c.settings_for("a/bc").timeout == 10


def test_a_model_without_settings_gets_empty_ones(tmp_path):
    assert cfg(tmp_path, "").settings_for("ollama/llama3") == ModelSettings()


def test_settings_never_leak_between_providers(tmp_path):
    c = cfg(tmp_path, PROXY)
    assert c.settings_for("gigachat-proxy/GigaChat-3-Pro").api_base == "http://localhost:8081/api/v1"
    assert c.settings_for("openrouter/deepseek").api_base is None       # тот самый баг общего api_base


# ---- обязательные и устаревшие настройки ----

@pytest.mark.parametrize("head", [
    "default_model: gigachat-proxy/Main\n",
    "default_model: m\nroutes:\n  validate:\n    model: gigachat-proxy/Fast\n",
    "default_model: m\nroutes:\n  validate:\n    model: m\n    fallback: [gigachat-proxy/Backup]\n",
])
def test_proxy_model_without_api_base_is_a_config_error_naming_the_model(tmp_path, head):
    with pytest.raises(ConfigError, match="gigachat-proxy/") as e:
        cfg(tmp_path, "", head=head)
    assert "api_base" in str(e.value)


def test_old_top_level_api_base_is_refused_with_a_migration_hint(tmp_path):
    with pytest.raises(ConfigError, match="models"):
        cfg(tmp_path, "api_base: http://localhost:8081/api/v1\n")


# ---- проверки значений ----

@pytest.mark.parametrize("body", [
    'models:\n  "x/*":\n    api_bse: http://a\n',               # опечатка в ключе
    'models:\n  "x/*":\n    api_base: localhost:8081\n',        # не URL
    'models:\n  "x/*":\n    timeout: 0\n',
    'models:\n  "x/*":\n    timeout: true\n',
    'models:\n  "x/*": yes\n',
    "models: yes\n",
])
def test_bad_model_settings_are_config_errors(tmp_path, body):
    with pytest.raises(ConfigError):
        cfg(tmp_path, body)


@pytest.mark.parametrize("pasted", ["sk-abcdefghijklmnopqrstuvwxyz123456", "AKIAIOSFODNN7EXAMPLE", "sk_live_abc123def456ghi789", "my key"])
def test_a_real_key_pasted_instead_of_a_variable_name_is_refused_and_never_echoed(tmp_path, pasted):
    with pytest.raises(ConfigError) as e:
        cfg(tmp_path, f'models:\n  "x/*":\n    api_key_env: "{pasted}"\n')
    assert pasted not in str(e.value) and "имя переменной" in str(e.value)


def test_a_normal_variable_name_is_accepted(tmp_path):
    assert cfg(tmp_path, 'models:\n  "openrouter/*":\n    api_key_env: OPENROUTER_API_KEY\n').settings_for("openrouter/a").api_key_env == "OPENROUTER_API_KEY"


# ---- CA-цепочка ----

def test_ca_bundle_is_resolved_against_the_config_dir_and_must_exist(tmp_path):
    (tmp_path / "certs").mkdir()
    (tmp_path / "certs" / "ca.pem").write_text("pem", encoding="utf-8")
    body = 'models:\n  "gigachat-proxy/*":\n    api_base: https://p/api/v1\n    ca_bundle: certs/ca.pem\n'
    assert cfg(tmp_path, body).settings_for("gigachat-proxy/a").ca_bundle == (tmp_path / "certs" / "ca.pem").resolve()
    with pytest.raises(ConfigError, match="не найден"):
        cfg(tmp_path, body.replace("certs/ca.pem", "certs/нет.pem"))


def test_ca_bundle_is_only_supported_for_the_proxy_adapter(tmp_path):
    (tmp_path / "ca.pem").write_text("pem", encoding="utf-8")
    with pytest.raises(ConfigError, match="gigachat-proxy"):
        cfg(tmp_path, 'models:\n  "openrouter/*":\n    ca_bundle: ca.pem\n')


# ---- реальный конфиг репозитория ----

def test_real_config_gives_the_proxy_its_address():
    from architect.cli.config import load_config as load
    c = load(DEFAULT_CONFIG)
    assert c.settings_for(c.default_model).api_base or not c.default_model.startswith("gigachat-proxy/")
