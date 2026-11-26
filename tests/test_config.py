"""Тесты чтения architect.yaml и промптов (задача 4)."""
import pytest

from architect.config import COMMANDS, DEFAULT_CONFIG, ConfigError, load_config, load_prompt


def write(tmp_path, text):
    p = tmp_path / "architect.yaml"
    p.write_text(text, encoding="utf-8")
    return p


def test_loads_values_and_defaults(tmp_path):
    cfg = load_config(write(tmp_path, "default_model: m1\n"))
    assert cfg.default_model == "m1" and cfg.api_base is None
    assert cfg.max_steps == 10 and cfg.routes == {}


def test_loads_routes_with_fallback(tmp_path):
    cfg = load_config(write(tmp_path, "default_model: m1\nroutes:\n  validate:\n    model: m2\n    fallback: [m3, m4]\n"))
    assert cfg.routes["validate"].model == "m2"
    assert cfg.routes["validate"].fallback == ["m3", "m4"]


def test_missing_file_gives_clear_error(tmp_path):
    with pytest.raises(ConfigError, match="не найден"):
        load_config(tmp_path / "nope.yaml")


def test_missing_default_model_is_error(tmp_path):
    with pytest.raises(ConfigError, match="default_model"):
        load_config(write(tmp_path, "api_base: x\n"))


def test_unknown_command_in_routes_is_error(tmp_path):
    with pytest.raises(ConfigError, match="Неизвестная команда"):
        load_config(write(tmp_path, "default_model: m\nroutes:\n  validat:\n    model: x\n"))


def test_broken_yaml_is_clear_error(tmp_path):
    with pytest.raises(ConfigError, match="разобрать"):
        load_config(write(tmp_path, "default_model: [oops\n"))


def test_real_config_is_valid():
    assert load_config(DEFAULT_CONFIG).default_model


@pytest.mark.parametrize("command", COMMANDS)
def test_real_prompts_exist_and_are_project_independent(command):
    text = load_prompt(command)
    assert text.strip()
    assert "doctor-appointment" not in text  # путь считается от --project


def test_unknown_prompt_is_error():
    with pytest.raises(ConfigError):
        load_prompt("deploy")
