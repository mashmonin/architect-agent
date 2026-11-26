"""Файлы для публикации: лицензия, README, метаданные пакета (spec 003, D1)."""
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
README = (REPO / "README.md").read_text(encoding="utf-8")


# ---- лицензия ----

def test_license_is_the_standard_mit_text_with_a_year_and_a_holder():
    text = (REPO / "LICENSE").read_text(encoding="utf-8")
    assert text.startswith("MIT License")
    assert re.search(r"Copyright \(c\) 20\d\d \S+", text)
    for clause in ("Permission is hereby granted, free of charge", "THE SOFTWARE IS PROVIDED \"AS IS\"",
                   "The above copyright notice and this permission notice shall be included"):
        assert clause in text


def test_package_metadata_declares_the_license_and_points_to_the_readme():
    project = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["license"] == "MIT" and project["readme"] == "README.md" and project["description"]
    assert "LICENSE" in project["license-files"]


# ---- README ----

def test_readme_has_the_sections_a_newcomer_needs():
    for heading in ("## Что умеет", "## Два режима", "## Быстрый старт", "## Что уходит наружу", "## Ограничения",
                    "## Лицензия"):
        assert heading in README, heading


def test_readme_is_honest_about_what_leaves_the_machine_and_what_is_unverified():
    for statement in ("mcp.structurizr.com", "best-effort, не гарантия", "--no-remote", "Codex", "не проверял",
                      "LITELLM_LOCAL_MODEL_COST_MAP", "ранняя версия"):
        assert statement in README or statement.lower() in README.lower(), statement


def test_every_relative_link_in_the_readme_points_to_an_existing_file():
    links = re.findall(r"\]\((?!https?://|#)([^)#\s]+)", README)
    assert links, "ссылок нет — регулярка устарела"
    assert [l for l in links if not (REPO / l).exists()] == []


def documented_commands():
    found = set()
    for line in README.splitlines():
        match = re.match(r"\s*(?:uv run )?architect (\w+)", line)
        if match:
            found.add(match.group(1))
    return sorted(found)


@pytest.mark.parametrize("command", documented_commands())
def test_every_command_shown_in_the_readme_really_exists(command):
    done = subprocess.run([sys.executable, "-m", "architect", command, "--help"], capture_output=True, text=True)
    assert done.returncode == 0, f"architect {command} --help: {done.stderr[-200:]}"


def test_the_readme_documents_every_user_facing_command():
    for command in ("validate", "analyze", "requirements", "increment", "doctor", "scan", "mcp", "guard", "prompt", "init"):
        assert command in README, command


# ---- скрытые сетевые запросы сторонних библиотек ----

def test_litellm_model_price_download_is_switched_off_by_default():
    code = "import os; os.environ.pop('LITELLM_LOCAL_MODEL_COST_MAP', None); import architect.cli.llm; print(os.environ['LITELLM_LOCAL_MODEL_COST_MAP'])"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.stdout.strip().splitlines()[-1] == "True"


def test_a_value_set_by_the_user_is_respected():
    code = "import os; os.environ['LITELLM_LOCAL_MODEL_COST_MAP'] = 'False'; import architect.cli.llm; print(os.environ['LITELLM_LOCAL_MODEL_COST_MAP'])"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.stdout.strip().splitlines()[-1] == "False"
