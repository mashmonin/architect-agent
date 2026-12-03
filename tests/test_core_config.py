"""Общая часть конфигурации (spec 003, задача A3): читается и CLI, и MCP-сервером, без default_model."""
import subprocess
import sys

import pytest

from architect.core.config import (ALL_CATEGORIES, DEFAULT_CONFIG, ConfigError, CoreConfig, McpConfig,
                                   load_core_config)
from architect.core.prompts import COMMANDS, load_prompt


def write(tmp_path, text):
    p = tmp_path / "architect.yaml"
    p.write_text(text, encoding="utf-8")
    return p


def test_works_without_default_model_the_mcp_server_does_not_need_it(tmp_path):
    cfg = load_core_config(write(tmp_path, "masking:\n  categories: [secrets]\n"))
    assert isinstance(cfg, CoreConfig) and cfg.masking.categories == {"secrets"} and cfg.mcp is None


def test_empty_file_means_safe_defaults(tmp_path):
    cfg = load_core_config(write(tmp_path, ""))
    assert cfg.masking.categories == ALL_CATEGORIES and cfg.mcp is None
    assert cfg.masking.terms_file == tmp_path / "masking.local.yaml"


def test_cli_only_keys_are_ignored_not_rejected(tmp_path):
    cfg = load_core_config(write(tmp_path, "default_model: m\napi_base: http://x\nroutes:\n  validate:\n    model: a\n"))
    assert cfg.masking.categories == ALL_CATEGORIES


def test_mcp_section_is_parsed(tmp_path):
    cfg = load_core_config(write(tmp_path, "mcp:\n  structurizr:\n    command: node\n    args: [a.js]\n    timeout: 5\n"))
    assert cfg.mcp == McpConfig(command="node", args=["a.js"], timeout=5)


@pytest.mark.parametrize("body", [
    "masking:\n  categories: [infrastucture]\n",     # опечатка в категории
    "masking:\n  categoris: [secrets]\n",            # опечатка в ключе
    "masking: yes\n",
    "mcp:\n  structurizr:\n    timeout: 0\n",
    "mcp:\n  other: {}\n",
    "- просто список\n",                              # файл не словарь
])
def test_bad_sections_are_errors_not_silent_weak_protection(tmp_path, body):
    with pytest.raises(ConfigError):
        load_core_config(write(tmp_path, body))


def test_missing_and_broken_file_are_clear_errors(tmp_path):
    with pytest.raises(ConfigError, match="не найден"):
        load_core_config(tmp_path / "нет.yaml")
    with pytest.raises(ConfigError, match="разобрать"):
        load_core_config(write(tmp_path, "masking: [oops\n"))


def test_real_config_is_readable_by_the_core_loader():
    cfg = load_core_config(DEFAULT_CONFIG)
    assert cfg.masking.categories == ALL_CATEGORIES and cfg.mcp is not None


def test_prompts_are_part_of_the_core():
    assert set(COMMANDS) == {"validate", "analyze", "requirements", "increment", "discover", "clean"}
    assert load_prompt("validate").strip()
    with pytest.raises(ConfigError):
        load_prompt("deploy")


@pytest.mark.parametrize("module", ["architect.core.config", "architect.core.prompts"])
def test_core_config_does_not_load_the_cli_side(module):
    code = (f"import sys, {module}; bad = [m for m in sys.modules if m.startswith('architect.cli') or m == 'litellm']; "
            "assert not bad, bad")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr[-300:]
