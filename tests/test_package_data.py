"""Данные пакета, поиск конфига и `architect init` (spec 003, D5, ADR 0015)."""
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

import architect
from architect.cli.config import load_config
from architect.core import config, gateway, init, prompts
from architect.core.config import (DEFAULT_CONFIG, config_base_dir, default_config_path, load_core_config,
                                   load_project_config)

PACKAGE = Path(architect.__file__).resolve().parent
REPO = PACKAGE.parents[1]


# ---- данные лежат внутри пакета ----

def test_prompts_and_default_config_live_inside_the_package():
    assert prompts.PROMPTS_DIR.resolve().is_relative_to(PACKAGE)
    assert DEFAULT_CONFIG.resolve().is_relative_to(PACKAGE) and DEFAULT_CONFIG.is_file()
    for command in prompts.COMMANDS:
        assert (prompts.PROMPTS_DIR / f"{command}.md").is_file()


def test_the_old_root_copies_are_gone():
    assert not (REPO / "prompts").exists() and not (REPO / "architect.yaml").exists()


def test_no_module_computes_paths_from_the_repository_layout():
    offenders = [str(p.relative_to(PACKAGE)) for p in PACKAGE.rglob("*.py")
                 if re.search(r"parents\[\d\]", p.read_text(encoding="utf-8")) and p.name != "__init__.py"
                 and "PACKAGE" not in p.read_text(encoding="utf-8")]
    assert offenders == [], offenders
    assert not hasattr(config, "ROOT") and not hasattr(gateway, "ROOT")


# ---- какой конфиг выбирается ----

def test_default_path_order_is_variable_then_local_file_then_builtin(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ARCHITECT_CONFIG", raising=False)
    assert default_config_path() == DEFAULT_CONFIG                              # ничего нет — встроенный
    (tmp_path / "architect.yaml").write_text("default_model: x/y\n", encoding="utf-8")
    assert default_config_path() == tmp_path / "architect.yaml"                 # свой файл в текущей папке
    monkeypatch.setenv("ARCHITECT_CONFIG", str(tmp_path / "other.yaml"))
    assert default_config_path() == tmp_path / "other.yaml"                     # переменная главнее


# ---- относительные пути ----

def test_builtin_config_resolves_relative_paths_from_the_current_folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert config_base_dir(DEFAULT_CONFIG) == tmp_path
    assert load_core_config(DEFAULT_CONFIG).masking.terms_file == tmp_path / "masking.local.yaml"


def test_a_users_config_resolves_relative_paths_from_its_own_folder(tmp_path):
    cfg = tmp_path / "sub" / "architect.yaml"
    cfg.parent.mkdir()
    cfg.write_text("masking:\n  terms_file: terms.yaml\n", encoding="utf-8")
    assert config_base_dir(cfg) == cfg.parent
    assert load_core_config(cfg).masking.terms_file == cfg.parent / "terms.yaml"


def test_server_and_guard_resolve_the_builtin_dictionary_against_the_project(tmp_path, monkeypatch):
    project = tmp_path / "proj"
    project.mkdir()
    monkeypatch.delenv("ARCHITECT_CONFIG", raising=False)
    monkeypatch.chdir(tmp_path)                                                  # текущая папка — НЕ проект
    assert load_project_config(project).masking.terms_file == project / "masking.local.yaml"


def test_the_builtin_cli_config_loads_from_any_folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ARCHITECT_CONFIG", raising=False)
    cfg = load_config()
    assert cfg.default_model.startswith("ollama/") and cfg.masking.terms_file == tmp_path / "masking.local.yaml"


def test_load_terms_without_arguments_looks_in_the_current_folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "masking.local.yaml").write_text("names:\n  - Секретное\n", encoding="utf-8")
    assert not gateway.load_terms().is_empty


# ---- architect init ----

def test_init_writes_the_builtin_config_and_says_what_to_do_next(tmp_path, capsys):
    assert init.main(["--dir", str(tmp_path)]) == 0
    assert (tmp_path / "architect.yaml").read_text(encoding="utf-8") == DEFAULT_CONFIG.read_text(encoding="utf-8")
    out = capsys.readouterr().out
    assert "architect doctor" in out


def test_init_never_overwrites_without_force(tmp_path, capsys):
    (tmp_path / "architect.yaml").write_text("мой конфиг\n", encoding="utf-8")
    assert init.main(["--dir", str(tmp_path)]) == 1
    assert (tmp_path / "architect.yaml").read_text(encoding="utf-8") == "мой конфиг\n"
    assert "--force" in capsys.readouterr().err
    assert init.main(["--dir", str(tmp_path), "--force"]) == 0
    assert (tmp_path / "architect.yaml").read_text(encoding="utf-8") == DEFAULT_CONFIG.read_text(encoding="utf-8")


def test_init_is_routed_without_litellm(tmp_path):
    code = ("import sys; sys.modules['litellm'] = None; from architect.main import main; "
            f"sys.exit(main(['init', '--dir', {str(tmp_path)!r}]))")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 0 and (tmp_path / "architect.yaml").is_file(), done.stderr[-300:]


def test_created_config_is_valid_and_loadable(tmp_path):
    init.main(["--dir", str(tmp_path)])
    assert load_config(tmp_path / "architect.yaml").default_model


# ---- настоящая установка в чистое окружение (по ARCHITECT_PACKAGING_TESTS=1) ----

packaging = pytest.mark.skipif(not os.environ.get("ARCHITECT_PACKAGING_TESTS"),
                               reason="нужны сборка и установка зависимостей: ARCHITECT_PACKAGING_TESTS=1")


@pytest.fixture(scope="module")
def installed(tmp_path_factory):
    work = tmp_path_factory.mktemp("pkg")
    subprocess.run(["uv", "build", "--wheel", "-o", str(work / "dist")], cwd=REPO, check=True, capture_output=True)
    wheel = next((work / "dist").glob("*.whl"))
    subprocess.run(["uv", "venv", str(work / "venv"), "-q"], check=True)
    python = work / "venv" / "bin" / "python"
    subprocess.run(["uv", "pip", "install", "--python", str(python), f"{wheel}[agent]"], check=True, capture_output=True)
    folder = work / "elsewhere"
    folder.mkdir()
    return type("Installed", (), {"wheel": wheel, "bin": work / "venv" / "bin" / "architect", "folder": folder})


@packaging
def test_wheel_contains_prompts_and_the_default_config(installed):
    names = zipfile.ZipFile(installed.wheel).namelist()
    for command in prompts.COMMANDS:
        assert f"architect/prompts/{command}.md" in names
    assert "architect/defaults/architect.yaml" in names


@packaging
def test_installed_package_works_from_a_foreign_folder(installed):
    def run(*args):
        return subprocess.run([str(installed.bin), *args], cwd=installed.folder, capture_output=True, text=True)
    assert prompts.load_prompt("validate").strip() in run("prompt", "validate").stdout
    assert run("scan", ".").returncode == 0
    doctor = run("doctor")                                                       # Ollama нет — но команда должна отработать
    assert "Конфиг" in doctor.stdout and "Промпты команд: найдены" in doctor.stdout
    assert run("init").returncode == 0 and (installed.folder / "architect.yaml").is_file()


@packaging
def test_installed_mcp_server_serves_tools_and_prompts(installed):
    from architect.core.mcp_client import McpSession
    with McpSession(str(installed.bin), ["mcp", "--project", str(installed.folder), "--no-remote"], timeout=60) as host:
        assert set(host.tool_names) == {"read_dsl", "read_structure", "scan", "clean_list", "init_status"}
        assert {p.name for p in host.prompts} == {"analyze", "requirements", "increment", "discover", "clean", "init"}
        assert "Structurizr" in host.get_prompt("analyze")
