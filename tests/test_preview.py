"""Предпросмотр маскирования (spec 002, задача 6)."""
import subprocess
import sys
from pathlib import Path

import pytest

from architect.core.gateway import Masker, Terms
from architect.core.preview import collect_files, format_report, preview_file

REPO = Path(__file__).resolve().parents[1]
DSL = ('zorblax = softwareSystem "Zorblax" "почта ivan@zorblax.example, password=Sup3rS3cret"\n'
       '// про Zorblax\n')


def make_masker():
    return Masker(terms=Terms(names=["Zorblax"]))


@pytest.fixture
def project(tmp_path):
    (tmp_path / "model.dsl").write_text(DSL, encoding="utf-8")
    (tmp_path / "notes.md").write_text("Заметка: Zorblax, 10.0.0.5\n", encoding="utf-8")
    (tmp_path / "logo.png").write_bytes(b"\x89PNG")  # не текст — пропускаем
    return tmp_path


# ---- Masker.replacements ----

def test_replacements_never_expose_secret_values():
    m = Masker()
    m.mask("password=Sup3rS3cret\nmail ivan@x.ru")
    assert m.replacements() == [("<SECRET_1>", "SECRET", None), ("<EMAIL_1>", "EMAIL", "ivan@x.ru")]


def test_replacements_are_in_order_of_appearance():
    m = Masker()
    m.mask("a@x.ru 10.0.0.1 b@x.ru")
    assert [p for p, _, _ in m.replacements()] == ["<EMAIL_1>", "<IP_1>", "<EMAIL_2>"]


# ---- сбор файлов ----

def test_collect_single_file(project):
    assert collect_files(project / "model.dsl") == [project / "model.dsl"]


def test_collect_directory_takes_only_text_files(project):
    assert [p.name for p in collect_files(project)] == ["model.dsl", "notes.md"]


def test_collect_skips_huge_files(project):
    (project / "big.txt").write_text("x" * 1_000_001, encoding="utf-8")
    assert "big.txt" not in [p.name for p in collect_files(project)]


def test_collect_missing_path_is_error(tmp_path):
    with pytest.raises(FileNotFoundError):
        collect_files(tmp_path / "nope")


# ---- отчёт ----

def report(project, **kw):
    masker = make_masker()
    reports = [preview_file(masker, f) for f in collect_files(project)]
    return format_report(reports, masker, root=project, **kw), reports, masker


def test_dsl_file_is_previewed_in_dsl_mode_text_file_in_plain_mode(project):
    _, reports, _ = report(project)
    by_name = {r.path.name: r for r in reports}
    assert by_name["model.dsl"].dsl and by_name["model.dsl"].masked.startswith('zorblax = softwareSystem "<NAME_1>"')
    assert not by_name["notes.md"].dsl and "Zorblax" not in by_name["notes.md"].masked


def test_secret_value_is_never_printed_whatever_the_flags(project):
    for flags in ({}, {"show_masked": True}, {"show_values": False}, {"show_masked": True, "show_values": False}):
        text, _, _ = report(project, **flags)
        assert "Sup3rS3cret" not in text, flags
        assert "<SECRET_1>" in text or "show_masked" not in flags


def test_values_shown_by_default_so_dictionary_can_be_checked(project):
    text, _, _ = report(project)
    assert "Zorblax" in text and "ivan@zorblax.example" in text and "(скрыто)" in text


def test_no_values_mode_hides_everything_but_placeholders(project):
    text, _, _ = report(project, show_values=False)
    assert "Zorblax" not in text and "ivan@zorblax.example" not in text and "10.0.0.5" not in text
    assert "<NAME_1>" in text and "<EMAIL_1>" in text


def test_show_masked_prints_what_goes_out(project):
    text, _, _ = report(project, show_masked=True)
    assert "что уйдёт наружу" in text and '"<NAME_1>"' in text


def test_counts_occurrences_per_file_and_total(project):
    text, reports, _ = report(project)
    model = next(r for r in reports if r.path.name == "model.dsl")
    assert model.occurrences == {"NAME": 2, "EMAIL": 1, "SECRET": 1}
    assert "Итого вхождений:" in text and "NAME ×3" in text  # 2 в model.dsl + 1 в notes.md


def test_report_says_nothing_found_and_warns_not_a_guarantee(tmp_path):
    (tmp_path / "a.txt").write_text("обычный текст", encoding="utf-8")
    masker = make_masker()
    text = format_report([preview_file(masker, tmp_path / "a.txt")], masker, root=tmp_path)
    assert "ничего не найдено" in text and "Заменить нечего" in text and "не гарантия" in text


# ---- скрипт целиком ----

def run_script(*args, cwd):
    return subprocess.run([sys.executable, str(REPO / "scripts" / "mask_preview.py"), *args],
                          capture_output=True, text=True, cwd=cwd)


def test_script_end_to_end(project, tmp_path_factory):
    cfg_dir = tmp_path_factory.mktemp("cfg")
    (cfg_dir / "terms.yaml").write_text("names:\n  - Zorblax\n", encoding="utf-8")
    (cfg_dir / "architect.yaml").write_text("default_model: m\nmasking:\n  terms_file: terms.yaml\n", encoding="utf-8")
    done = run_script(str(project), "--config", str(cfg_dir / "architect.yaml"), cwd=project)
    assert done.returncode == 0, done.stderr
    assert "<NAME_1>" in done.stdout and "Sup3rS3cret" not in done.stdout


def test_script_reports_missing_target_without_traceback(tmp_path):
    done = run_script(str(tmp_path / "nope"), cwd=tmp_path)
    assert done.returncode != 0 and "Ошибка" in done.stderr and "Traceback" not in done.stderr


def test_script_needs_no_default_model_it_uses_only_the_core_config(project, tmp_path_factory):
    cfg_dir = tmp_path_factory.mktemp("core_cfg")
    (cfg_dir / "terms.yaml").write_text("names:\n  - Zorblax\n", encoding="utf-8")
    (cfg_dir / "architect.yaml").write_text("masking:\n  terms_file: terms.yaml\n", encoding="utf-8")   # без default_model
    done = run_script(str(project), "--config", str(cfg_dir / "architect.yaml"), cwd=project)
    assert done.returncode == 0, done.stderr
    assert "<NAME_1>" in done.stdout
