"""Сторож `scan`: что чувствительного лежит в файлах — без значений (spec 003, задача B1, ADR 0011)."""
import subprocess
import sys
from pathlib import Path

import pytest

from architect.core.gateway import Masker, Terms
from architect.core.scan import ScanError, format_report, main, scan_target

SECRET, EMAIL, IP, NAME = "Sup3rS3cret", "ivan@zorblax.example", "10.0.0.5", "Zorblax"
DSL = (f'zorblax = softwareSystem "{NAME}" "Почта {EMAIL}"\n'
       f'// сервер {IP}\n'
       f'// пароль: password={SECRET}\n')
VALUES = [SECRET, EMAIL, IP, NAME]
REPO = Path(__file__).resolve().parents[1]


def masker():
    return Masker(terms=Terms(names=[NAME]))


@pytest.fixture
def project(tmp_path):
    (tmp_path / "model.dsl").write_text(DSL, encoding="utf-8")
    (tmp_path / "notes.md").write_text("чисто\n", encoding="utf-8")
    (tmp_path / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00")
    return tmp_path


def config(tmp_path, body="masking:\n  terms_file: terms.yaml\n"):
    (tmp_path / "terms.yaml").write_text(f"names:\n  - {NAME}\n", encoding="utf-8")
    path = tmp_path / "architect.yaml"
    path.write_text(body, encoding="utf-8")
    return path


# ---- находки ----

def test_findings_have_file_line_and_kind(project):
    report = scan_target(project, masker())
    found = {(f.path, f.line, f.kind) for f in report.findings}
    assert ("model.dsl", 1, "NAME") in found and ("model.dsl", 1, "EMAIL") in found
    assert ("model.dsl", 2, "IP") in found and ("model.dsl", 3, "SECRET") in found
    assert report.files_scanned == 2          # .png пропущен


def test_findings_are_sorted_and_secrets_are_flagged(project):
    report = scan_target(project, masker())
    assert report.findings == sorted(report.findings, key=lambda f: (f.path, f.line, f.kind))
    assert report.has_secrets


def test_dsl_identifier_is_not_a_finding_only_strings_and_comments(project):
    (project / "model.dsl").write_text('zorblax = softwareSystem "Другое"\n', encoding="utf-8")
    assert not any(f.kind == "NAME" for f in scan_target(project, masker()).findings)


def test_categories_are_respected(project):
    report = scan_target(project, Masker(categories={"personal"}, terms=Terms(names=[NAME])))
    assert {f.kind for f in report.findings} == {"EMAIL"}


def test_single_file_target(project):
    report = scan_target(project / "model.dsl", masker())
    assert report.files_scanned == 1 and report.findings[0].path == "model.dsl"


# ---- главное свойство: значений в отчёте нет ----

def test_report_never_contains_any_value(project):
    text = format_report(scan_target(project, masker()))
    for value in VALUES:
        assert value not in text, f"{value!r} попало в отчёт"
    assert "model.dsl" in text and "SECRET" in text


def test_cli_output_never_contains_any_value_in_any_mode(project, capsys):
    cfg = config(project)
    for flags in ([], ["--strict"]):
        main([str(project), "--config", str(cfg), *flags])
        out = capsys.readouterr()
        for value in VALUES:
            assert value not in out.out + out.err, f"{value!r} в выводе {flags}"


def test_clean_report_says_so_and_is_honest_about_limits(tmp_path):
    (tmp_path / "a.txt").write_text("обычный текст", encoding="utf-8")
    text = format_report(scan_target(tmp_path, masker()))
    assert "не найдено" in text and "не гарантия" in text


# ---- коды выхода ----

def test_exit_1_when_secrets_found(project):
    assert main([str(project), "--config", str(config(project))]) == 1


def test_exit_0_when_only_non_secret_findings(project):
    (project / "model.dsl").write_text(f'a = softwareSystem "x" "{EMAIL}"\n', encoding="utf-8")
    assert main([str(project), "--config", str(config(project))]) == 0


def test_strict_fails_on_any_finding(project):
    (project / "model.dsl").write_text(f'a = softwareSystem "x" "{EMAIL}"\n', encoding="utf-8")
    assert main([str(project), "--config", str(config(project)), "--strict"]) == 1


def test_exit_0_when_clean(tmp_path):
    (tmp_path / "a.txt").write_text("чисто", encoding="utf-8")
    assert main([str(tmp_path), "--config", str(config(tmp_path))]) == 0


def test_exit_2_on_missing_path_and_bad_config(project, capsys):
    assert main([str(project / "нет"), "--config", str(config(project))]) == 2
    bad = project / "bad.yaml"
    bad.write_text("masking:\n  categories: [infrastucture]\n", encoding="utf-8")
    assert main([str(project), "--config", str(bad)]) == 2
    assert "Ошибка" in capsys.readouterr().err


def test_explicitly_given_but_missing_config_is_an_error(project):
    assert main([str(project), "--config", str(project / "нет.yaml")]) == 2


def test_default_config_is_optional_when_not_given(project, monkeypatch):
    monkeypatch.setenv("ARCHITECT_CONFIG", str(project / "нет.yaml"))     # конфига по умолчанию нет
    assert main([str(project)]) == 1          # конфига нет — все категории включены, секрет найден


def test_warns_when_names_enabled_but_dictionary_missing(tmp_path, capsys):
    (tmp_path / "a.txt").write_text("чисто", encoding="utf-8")
    cfg = tmp_path / "architect.yaml"
    cfg.write_text("masking:\n  terms_file: нет.yaml\n", encoding="utf-8")
    main([str(tmp_path), "--config", str(cfg)])
    assert "Словарь названий пуст или не найден" in capsys.readouterr().err


# ---- песочница для MCP-сервера ----

def test_target_must_stay_inside_root(project):
    outside = project.parent / "outside_dir"
    outside.mkdir(exist_ok=True)
    (outside / "x.txt").write_text(f"password={SECRET}", encoding="utf-8")
    with pytest.raises(ScanError, match="вне директории"):
        scan_target("../outside_dir", masker(), root=project)
    with pytest.raises(ScanError, match="вне директории"):
        scan_target(outside, masker(), root=project)


def test_symlink_escape_is_refused(project):
    outside = project.parent / "link_dir"
    outside.mkdir(exist_ok=True)
    (project / "link").symlink_to(outside)
    with pytest.raises(ScanError, match="вне директории"):
        scan_target("link", masker(), root=project)


def test_relative_path_inside_root_works(project):
    (project / "sub").mkdir()
    (project / "sub" / "a.dsl").write_text(f'x "{EMAIL}"\n', encoding="utf-8")
    report = scan_target("sub", masker(), root=project)
    assert [(f.path, f.kind) for f in report.findings] == [("a.dsl", "EMAIL")]


def test_missing_target_is_scan_error(project):
    with pytest.raises(ScanError, match="не найден"):
        scan_target("нет", masker(), root=project)


# ---- подкоманда ----

def test_dispatcher_routes_scan_without_litellm(project):
    code = ("import sys; sys.modules['litellm'] = None; from architect.main import main; "
            f"sys.exit(main(['scan', {str(project)!r}, '--config', {str(config(project))!r}]))")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 1 and "model.dsl" in done.stdout and "Traceback" not in done.stderr
    for value in VALUES:
        assert value not in done.stdout + done.stderr


# ---- «чисто» не должно вводить в заблуждение: отчёт говорит, что не проверялось ----

def test_clean_report_says_names_were_not_checked_when_dictionary_is_empty(tmp_path):
    (tmp_path / "a.txt").write_text("обычный текст", encoding="utf-8")
    text = format_report(scan_target(tmp_path, Masker()))      # словаря нет, все категории включены
    assert "Чувствительных данных не найдено" in text
    assert "Не проверялись" in text and "названия систем" in text and "словарь" in text


def test_report_lists_categories_switched_off_in_config(tmp_path):
    (tmp_path / "a.txt").write_text("текст", encoding="utf-8")
    text = format_report(scan_target(tmp_path, Masker(categories={"secrets"})))
    assert "Не проверялись" in text and "personal" in text and "infrastructure" in text


def test_no_not_checked_note_when_everything_was_checked(tmp_path):
    (tmp_path / "a.txt").write_text("текст", encoding="utf-8")
    text = format_report(scan_target(tmp_path, Masker(terms=Terms(names=[NAME]))))
    assert "Не проверялись" not in text


def test_not_checked_note_is_present_in_the_report_text_not_only_in_stderr(project, capsys):
    cfg = project / "architect.yaml"
    cfg.write_text("masking:\n  terms_file: нет.yaml\n", encoding="utf-8")
    main([str(project), "--config", str(cfg)])
    assert "Не проверялись" in capsys.readouterr().out


def test_scan_treats_code_files_like_the_guard_does(tmp_path):
    (tmp_path / "client.py").write_text('api_key = os.environ.get("K", "")\ntoken = None\n', encoding="utf-8")
    (tmp_path / "settings.py").write_text('PASSWORD = "hunter2-real"\n', encoding="utf-8")
    (tmp_path / "prod.env").write_text("DB_PASSWORD=hunter2\n", encoding="utf-8")
    report = scan_target(tmp_path, masker())
    assert {(f.path, f.kind) for f in report.findings} == {("settings.py", "SECRET"), ("prod.env", "SECRET")}


def test_code_mode_is_what_decides_for_unquoted_assignments(tmp_path):
    (tmp_path / "odd.py").write_text("password=hunter2\n", encoding="utf-8")        # в коде так не пишут: не секрет
    (tmp_path / "prod.cfg").write_text("password=hunter2\n", encoding="utf-8")       # а в конфиге — секрет
    report = scan_target(tmp_path, masker())
    assert {(f.path, f.kind) for f in report.findings} == {("prod.cfg", "SECRET")}


def test_files_named_exactly_dotenv_are_scanned(tmp_path):
    (tmp_path / ".env").write_text("API_TOKEN=abc123XYZ789\n", encoding="utf-8")
    (tmp_path / ".env.local").write_text("DB_PASSWORD=hunter2\n", encoding="utf-8")
    report = scan_target(tmp_path, masker())
    assert {f.path for f in report.findings} == {".env", ".env.local"}


# ---- каталоги зависимостей и сборки (spec 008, задача 1) ----

def with_dependencies(tmp_path):
    for folder in ("src", "web/node_modules/lib", "build", ".venv"):
        (tmp_path / folder).mkdir(parents=True)
        (tmp_path / folder / "a.env").write_text(f"password={SECRET}\n", encoding="utf-8")
    (tmp_path / "builder").mkdir()
    (tmp_path / "builder" / "a.env").write_text("x=1\n", encoding="utf-8")
    (tmp_path / "notes").mkdir()
    (tmp_path / "notes" / "build").write_text("файл с таким именем — не каталог\n", encoding="utf-8")
    return tmp_path


def test_dependency_and_build_folders_are_skipped_and_named(tmp_path):
    report = scan_target(with_dependencies(tmp_path), masker())
    assert [f.path for f in report.findings] == ["src/a.env"]
    assert report.files_scanned == 3                      # src, builder и файл notes/build: пропускаются только каталоги с точным именем
    note = next(n for n in report.not_checked if "зависимостей" in n)
    for folder in (".venv", "build", "web/node_modules"):
        assert folder in note
    assert "--include-deps" in note and "builder" not in note
    assert SECRET not in format_report(report)


def test_include_deps_looks_everywhere(tmp_path):
    report = scan_target(with_dependencies(tmp_path), masker(), include_deps=True)
    assert {f.path for f in report.findings} == {"src/a.env", "web/node_modules/lib/a.env", "build/a.env", ".venv/a.env"}
    assert not any("зависимостей" in n for n in report.not_checked)


@pytest.mark.parametrize("target", ["build", "web/node_modules"])
def test_a_folder_named_as_the_target_is_scanned(tmp_path, target):
    project = with_dependencies(tmp_path)
    assert scan_target(project / target, masker()).has_secrets
    assert scan_target(target, masker(), root=project).has_secrets          # так же и через MCP


def test_a_long_list_of_skipped_folders_is_cut(tmp_path):
    for number in range(14):
        (tmp_path / f"m{number:02}" / "dist").mkdir(parents=True)
    note = next(n for n in scan_target(tmp_path, masker()).not_checked if "зависимостей" in n)
    assert "и ещё 4" in note


def test_cli_flag_includes_dependencies(tmp_path, capsys):
    project = with_dependencies(tmp_path / "p")
    options = ["--config", str(config(tmp_path))]
    main([str(project), *options])
    assert "web/node_modules/lib/a.env" not in capsys.readouterr().out
    main([str(project), "--include-deps", *options])
    assert "web/node_modules/lib/a.env" in capsys.readouterr().out
