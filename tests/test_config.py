"""Тесты чтения architect.yaml и промптов (задача 4)."""
import re

import pytest

from architect.cli.config import load_config
from architect.core.config import DEFAULT_CONFIG, ConfigError
from architect.core.prompts import COMMANDS, load_prompt


def write(tmp_path, text):
    p = tmp_path / "architect.yaml"
    p.write_text(text, encoding="utf-8")
    return p


def test_loads_values_and_defaults(tmp_path):
    cfg = load_config(write(tmp_path, "default_model: m1\n"))
    assert cfg.default_model == "m1" and cfg.models == [] and cfg.settings_for("m1").api_base is None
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
        load_config(write(tmp_path, "max_steps: 5\n"))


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
    text = text.replace("/usr/local/structurizr/", "")  # путь внутри контейнера просмотрщика, не проект (spec 004)
    assert not re.search(r"[\w-]+/structurizr/", text), "в промпте жёстко задан путь проекта"   # путь считается от --project


def test_unknown_prompt_is_error():
    with pytest.raises(ConfigError):
        load_prompt("deploy")


# ---- секция masking (spec 002, задача 4) ----

from pathlib import Path  # noqa: E402

from architect.core.gateway import ALL_CATEGORIES, Masker  # noqa: E402


def masking_cfg(tmp_path, body):
    return load_config(write(tmp_path, "default_model: m\n" + body))


def test_masking_defaults_to_everything_when_section_absent(tmp_path):
    cfg = load_config(write(tmp_path, "default_model: m\n"))
    assert cfg.masking.categories == ALL_CATEGORIES
    assert cfg.masking.terms_file == tmp_path / "masking.local.yaml"


def test_masking_explicit_categories(tmp_path):
    cfg = masking_cfg(tmp_path, "masking:\n  categories: [secrets, personal]\n")
    assert cfg.masking.categories == {"secrets", "personal"}


def test_masking_null_categories_means_all(tmp_path):
    assert masking_cfg(tmp_path, "masking:\n  categories:\n").masking.categories == ALL_CATEGORIES


def test_masking_empty_list_is_explicit_off(tmp_path):
    assert masking_cfg(tmp_path, "masking:\n  categories: []\n").masking.categories == frozenset()


def test_masking_unknown_category_is_error(tmp_path):
    with pytest.raises(ConfigError, match="infrastucture"):
        masking_cfg(tmp_path, "masking:\n  categories: [secrets, infrastucture]\n")


@pytest.mark.parametrize("body", [
    "masking: yes\n",                          # не словарь
    "masking:\n  categoris: [secrets]\n",      # опечатка в ключе
    "masking:\n  categories: secrets\n",       # не список
    "masking:\n  categories: [1, 2]\n",        # не строки
    "masking:\n  terms_file: 5\n",             # не путь
    "masking:\n  terms_file: ''\n",            # пустой путь
])
def test_masking_bad_config_is_error(tmp_path, body):
    with pytest.raises(ConfigError):
        masking_cfg(tmp_path, body)


def test_terms_file_relative_to_config_dir(tmp_path):
    cfg = masking_cfg(tmp_path, "masking:\n  terms_file: secrets/terms.yaml\n")
    assert cfg.masking.terms_file == (tmp_path / "secrets" / "terms.yaml").resolve()


def test_terms_file_absolute_and_home_are_supported(tmp_path):
    elsewhere = tmp_path / "elsewhere" / "terms.yaml"
    assert masking_cfg(tmp_path, f"masking:\n  terms_file: {elsewhere}\n").masking.terms_file == elsewhere
    home = masking_cfg(tmp_path, "masking:\n  terms_file: ~/terms.yaml\n").masking.terms_file
    assert home == (Path.home() / "terms.yaml").resolve()


def test_real_config_masks_everything_by_default():
    cfg = load_config(DEFAULT_CONFIG)
    assert cfg.masking.categories == ALL_CATEGORIES
    assert cfg.masking.terms_file.name == "masking.local.yaml"


def test_categories_from_config_drive_the_masker(tmp_path):
    cfg = masking_cfg(tmp_path, "masking:\n  categories: [personal]\n")
    masker = Masker(categories=cfg.masking.categories)
    assert masker.mask("a@x.ru 10.0.0.1 password=zzzz") == "<EMAIL_1> 10.0.0.1 password=zzzz"
