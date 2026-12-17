"""Демонстрационный проект и чек-лист ручной проверки (spec 003, B7/D3)."""
import re
import subprocess
from pathlib import Path

from architect.core.config import load_project_config
from architect.core.dsl import flatten
from architect.core.gateway import Masker, build_masker
from architect.core.scan import format_report, scan_target

from hygiene import FORBIDDEN
from mcp_helpers import serve

REPO = Path(__file__).resolve().parents[1]
EXAMPLE = REPO / "examples" / "synthetic-project"
CHECKLIST = (REPO / "docs" / "manual-check.md").read_text(encoding="utf-8")
PLANTED = ["support@zorblax-clinic.example", "+7 (495) 123-45-67", "10.77.0.5", "wiki.corp.example", "Qq7-Synthetic-Pa55"]


def masker():
    config = load_project_config(EXAMPLE)
    return build_masker(config.masking.categories, config.masking.terms_file)


# ---- сам проект ----

def test_includes_are_expanded_across_files():
    text = flatten(EXAMPLE, "structurizr/workspace.dsl").text
    assert "!include" not in text and "zorblaxPortal = softwareSystem" in text and "systemContext zorblaxPortal" in text


def test_scan_finds_every_planted_kind_and_prints_no_value():
    report = scan_target(EXAMPLE, masker())
    kinds = {f.kind for f in report.findings}
    assert {"SECRET", "EMAIL", "PHONE", "IP", "URL", "NAME"} <= kinds
    text = format_report(report)
    for value in PLANTED + ["Zorblax Clinic"]:
        assert value not in text, value


def test_project_masking_hides_everything_planted_but_keeps_code_identifiers():
    flat = flatten(EXAMPLE, "structurizr/workspace.dsl").text
    masked = Masker(terms=masker().terms).mask(flat, dsl=True)
    for value in PLANTED + ["Zorblax Clinic", "ZorblaxPortal"]:
        assert value not in masked, value
    assert "zorblaxPortal = softwareSystem" in masked        # идентификатор кода цел (ADR 0006)


def test_server_starts_on_the_example_and_uses_its_own_config(env):
    with serve(env, "--no-remote", config=False, project=EXAMPLE) as s:
        assert set(s.tool_names) == {"read_dsl", "read_structure", "scan", "clean_list", "init_status"}
        assert "zorblaxPortal = softwareSystem" in s.call("read_dsl", {"path": "structurizr/workspace.dsl"}).text
        assert "SECRET" in s.call("scan", {}).text


# ---- чек-лист не расходится с проектом ----

def test_checklist_numbers_match_the_real_files():
    flat = flatten(EXAMPLE, "structurizr/workspace-broken.dsl")
    line = next(i for i, l in enumerate(flat.text.splitlines(), 1) if "zorblaxPortal.nope" in l)
    origin, number = flat.origins[line - 1]
    assert f"at line {line}" in CHECKLIST and f"{line} → {origin}:{number}" in CHECKLIST
    model = (EXAMPLE / "structurizr/domains/portal/model.dsl").read_text(encoding="utf-8").splitlines()
    secret_line = next(i for i, l in enumerate(model, 1) if "db_password" in l)
    assert f"строки: {secret_line}" in CHECKLIST and f"на строке {secret_line} файла" in CHECKLIST


def test_every_repository_path_in_the_checklist_exists():
    # пути ищем во всём тексте, в том числе внутри блоков кода (команды sed и т. п.)
    paths = {p.rstrip(".,;:)") for p in re.findall(r"(?<![\w.-])((?:examples|docs|scripts)/[\w./-]+)", CHECKLIST)}
    assert paths, "в чек-листе нет путей — регулярка устарела"
    created_by_the_user = {"examples/synthetic-project/.mcp.json", "examples/synthetic-project/.claude/"}   # шаги 0 и 10
    missing = sorted(p for p in paths - created_by_the_user if not (REPO / p).exists())
    assert not missing, missing


def test_checklist_steps_are_numbered_without_gaps():
    numbers = [int(n) for n in re.findall(r"^\| (\d+) \|", CHECKLIST, flags=re.M)]
    assert numbers == list(range(1, len(numbers) + 1)) and len(numbers) >= 15


def test_generated_files_of_the_manual_check_are_gitignored():
    ignored = (REPO / ".gitignore").read_text(encoding="utf-8").split()
    assert "examples/synthetic-project/.mcp.json" in ignored and "examples/synthetic-project/.claude/" in ignored


# ---- примеры вымышленные ----

def test_examples_and_docs_contain_no_real_project_names():
    # только то, что попадёт в репозиторий: личные файлы из .gitignore (.mcp.json, docker-compose.override.yml) не проверяем
    names = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "examples", "docs"],
                           cwd=REPO, capture_output=True, text=True, check=True).stdout.splitlines()
    offenders = []
    for name in names:
        path = REPO / name
        if path.is_file():
            text = path.read_text(encoding="utf-8", errors="replace").lower()
            offenders += [f"{name}: {word}" for word in FORBIDDEN if word in text]
    assert not offenders, offenders
