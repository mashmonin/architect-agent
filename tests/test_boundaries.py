"""Границы зависимостей: ядро и MCP-часть не зависят от LLM-библиотек (spec 003, задача A1, ADR 0011)."""
import re
import subprocess
import sys
from pathlib import Path

import pytest

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    import tomli as tomllib

REPO = Path(__file__).resolve().parents[1]
# сторона LLM: ни ядро, ни MCP-сервер не должны её загружать
LLM_SIDE = ("litellm", "architect.cli.llm", "architect.cli.agent", "architect.cli.router", "architect.cli")
CORE_MODULES = ["architect.core.gateway", "architect.core.dsl", "architect.core.tools", "architect.core.mcp_client",
                "architect.core.structurizr", "architect.core.preview", "architect.core.config", "architect.core.prompts",
                "architect.core.scan", "architect.core.init_status", "architect.core.hosting", "architect.mcp_server", "architect.mcp_server.server"]


@pytest.mark.parametrize("module", CORE_MODULES)
def test_core_module_does_not_load_llm_side(module):
    code = f"import sys, {module}; bad = [m for m in {LLM_SIDE!r} if m in sys.modules]; assert not bad, bad"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, f"{module} тянет сторону LLM: {done.stderr[-300:]}"


def _project():
    return tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))


def _names(requirements):
    return {re.split(r"[<>=!~;\[ ]", r, maxsplit=1)[0].lower() for r in requirements}


def test_litellm_is_not_a_base_dependency():
    assert "litellm" not in _names(_project()["project"]["dependencies"])


def test_litellm_lives_in_the_agent_extra():
    assert "litellm" in _names(_project()["project"]["optional-dependencies"]["agent"])


def test_base_install_has_what_the_mcp_server_needs():
    assert {"mcp", "pyyaml", "httpx"} <= _names(_project()["project"]["dependencies"])


def test_dev_group_keeps_litellm_so_the_whole_suite_runs():
    assert "litellm" in _names(_project()["dependency-groups"]["dev"])


# ---- расположение модулей после переноса в подпакеты (задача A2) ----

def test_data_files_are_found_from_the_package_not_from_the_repository():
    # данные пакета лежат рядом с кодом и попадают в wheel (ADR 0015); подробные проверки — в test_package_data.py
    from architect.core import config, prompts
    package = REPO / "src" / "architect"
    assert prompts.PROMPTS_DIR == package / "prompts" and (prompts.PROMPTS_DIR / "validate.md").is_file()
    assert config.DEFAULT_CONFIG == package / "defaults" / "architect.yaml" and config.DEFAULT_CONFIG.is_file()


def test_packages_exist_and_old_flat_modules_are_gone():
    src = REPO / "src" / "architect"
    for package in ("core", "cli", "mcp_server"):
        assert (src / package / "__init__.py").is_file()
    for old in ("gateway", "dsl", "tools", "mcp_client", "structurizr", "preview", "agent", "llm", "router"):
        assert not (src / f"{old}.py").exists(), f"{old}.py остался на старом месте"
