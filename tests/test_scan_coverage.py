"""`scan` читает все текстовые файлы и знает, что пропустил (spec 009). Значения вымышленные."""
import os

import pytest

from architect.core.gateway import Masker, Terms
from architect.core.preview import MAX_FILE_BYTES
from architect.core.scan import (BINARY, OUTSIDE_LINK, READ, SCAN, TOO_BIG, UNREADABLE, format_files, format_report, main,
                                 scan_target)

SECRET = "Fk9Qz7Lm2Rt"
LINE = f"DB_PASSWORD={SECRET}\n"


def write(root, name, content=LINE):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content if isinstance(content, bytes) else content.encode())
    return path


def scan(target, **options):
    report = scan_target(target, Masker({"secrets"}), **options)
    assert SECRET not in format_report(report)
    return report


def outcomes(report):
    return dict(report.files)


# ---- все текстовые файлы, независимо от расширения ----

@pytest.mark.parametrize("name, content", [
    ("Dockerfile", f"ENV DB_PASSWORD={SECRET}\n"),
    ("app.dockerfile", f"ENV DB_PASSWORD={SECRET}\n"),
    ("Makefile", LINE),
    (".npmrc", f"//registry.example.org/:_authToken={SECRET}\n"),
    ("build.gradle", f'password = "{SECRET}"\n'),
    ("main.tf", f'password = "{SECRET}"\n'),
    ("Jenkinsfile", LINE),
    ("settings.unknownformat", LINE),
    ("deploy", LINE),
])
def test_a_secret_is_found_whatever_the_file_is_called(tmp_path, name, content):
    write(tmp_path, name, content)
    report = scan(tmp_path)
    assert [(f.path, f.line, f.kind) for f in report.findings] == [(name, 1, "SECRET")]
    assert outcomes(report) == {name: READ} and report.files_scanned == 1


def test_windows_line_ends_keep_line_numbers(tmp_path):
    write(tmp_path, "a.conf", f"x=1\r\ny=2\r\npassword={SECRET}\r\n")
    assert [f.line for f in scan(tmp_path).findings] == [3]


# ---- что не читается — названо ----

def test_binary_files_are_not_read_and_are_recorded(tmp_path):
    write(tmp_path, "lib.jar", b"PK\x00\x00" + LINE.encode())
    write(tmp_path, "looks-like-text.yaml", LINE.encode() + b"\x00")
    report = scan(tmp_path)
    assert report.findings == [] and report.files_scanned == 0
    assert outcomes(report) == {"lib.jar": BINARY, "looks-like-text.yaml": BINARY}


def test_too_big_files_are_not_read_and_are_recorded(tmp_path):
    write(tmp_path, "dump.sql", LINE + "x" * MAX_FILE_BYTES)
    write(tmp_path, "fits.sql", LINE + "x" * (MAX_FILE_BYTES - len(LINE)))
    report = scan(tmp_path)
    assert outcomes(report) == {"dump.sql": TOO_BIG, "fits.sql": READ}
    assert [f.path for f in report.findings] == ["fits.sql"]


def test_links_leading_outside_the_target_are_not_followed(tmp_path):
    outside, project = tmp_path / "outside", tmp_path / "project"
    write(outside, "secret.env")
    write(project, "real/a.txt", "чисто\n")
    (project / "file-link.env").symlink_to(outside / "secret.env")
    (project / "dir-link").symlink_to(outside, target_is_directory=True)
    (project / "inner-dir-link").symlink_to(project / "real", target_is_directory=True)   # содержимое и так просмотрено
    report = scan(project)
    assert report.findings == []
    assert outcomes(report) == {"dir-link": OUTSIDE_LINK, "file-link.env": OUTSIDE_LINK, "real/a.txt": READ}
    assert scan(".", root=project).findings == []                                        # так же и через MCP


def test_a_link_inside_the_target_is_read_and_a_broken_one_is_recorded(tmp_path):
    write(tmp_path, "real.env")
    (tmp_path / "copy.env").symlink_to(tmp_path / "real.env")
    (tmp_path / "broken.env").symlink_to(tmp_path / "gone.env")
    report = scan(tmp_path)
    assert outcomes(report) == {"broken.env": UNREADABLE, "copy.env": READ, "real.env": READ}


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="нет именованных каналов")
def test_a_named_pipe_does_not_hang_the_scan(tmp_path):
    os.mkfifo(tmp_path / "pipe")
    assert outcomes(scan(tmp_path)) == {"pipe": UNREADABLE}


@pytest.mark.skipif(getattr(os, "geteuid", lambda: 0)() == 0, reason="root читает всё")
def test_an_unreadable_file_or_folder_does_not_stop_the_scan(tmp_path):
    closed, folder = write(tmp_path, "closed.env"), write(tmp_path, "locked/inner.env").parent
    write(tmp_path, "open.env")
    closed.chmod(0)
    folder.chmod(0)
    try:
        report = scan(tmp_path)
    finally:
        closed.chmod(0o600)
        folder.chmod(0o700)
    assert outcomes(report) == {"closed.env": UNREADABLE, "locked": UNREADABLE, "open.env": READ}


@pytest.mark.parametrize("folder", [".pytest_cache", ".mypy_cache", ".ruff_cache"])
def test_tool_caches_are_skipped_and_named(tmp_path, folder):
    write(tmp_path, f"{folder}/v/data")
    report = scan(tmp_path)
    assert report.files == [] and any(folder in note for note in report.not_checked)
    assert scan(tmp_path, include_deps=True).findings


def test_a_single_file_target_follows_the_same_rules(tmp_path):
    assert outcomes(scan(write(tmp_path, "Dockerfile"))) == {"Dockerfile": READ}
    assert outcomes(scan(write(tmp_path, "x.bin", b"\x00"))) == {"x.bin": BINARY}
    link = tmp_path / "named.env"                           # ссылку, названную целью явно, читаем
    link.symlink_to(tmp_path / "Dockerfile")
    assert outcomes(scan(link)) == {"named.env": READ}


# ---- lock-файлы: только секреты ----

NOISE = ('"resolved": "https://registry.example.org/a/-/a-1.0.0.tgz",\n'
         "author = ivan@zorblax.example host 10.0.0.5 db.corp.internal Zorblax\n")
LOCKS = ["package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml", "yarn.lock", "uv.lock", "Cargo.lock", "web/Package-Lock.json"]


def everything(target):
    report = scan_target(target, Masker(terms=Terms(names=["Zorblax"])))
    assert SECRET not in format_report(report)
    return report


@pytest.mark.parametrize("name", LOCKS)
def test_addresses_and_names_in_a_lock_file_are_not_reported(tmp_path, name):
    write(tmp_path, name, NOISE)
    report = everything(tmp_path)
    assert report.findings == [] and outcomes(report) == {name: READ}


@pytest.mark.parametrize("line", [
    f'"resolved": "https://ci:{SECRET}@registry.example.org/a.tgz"',
    f'"resolved": "https://registry.example.org/a.tgz?access_token={SECRET}"',
    f"//registry.example.org/:_authToken={SECRET}",
])
@pytest.mark.parametrize("name", ["package-lock.json", "yarn.lock"])
def test_a_secret_in_a_lock_file_is_still_reported(tmp_path, name, line):
    write(tmp_path, name, NOISE + line + "\n")
    assert [(f.kind, f.line) for f in everything(tmp_path).findings] == [("SECRET", 3)]


@pytest.mark.parametrize("name", ["package.json", "lock.json", "unlock.txt", "app.lock.yaml"])
def test_ordinary_files_with_similar_names_are_searched_fully(tmp_path, name):
    write(tmp_path, name, NOISE)
    assert {"URL", "EMAIL", "NAME"} <= {f.kind for f in everything(tmp_path).findings}


def test_switched_off_secrets_stay_off_in_lock_files(tmp_path):
    write(tmp_path, "yarn.lock", NOISE + LINE)
    assert scan_target(tmp_path, Masker({"infrastructure"})).findings == []


# ---- сводка пропущенного и полный список ----

@pytest.fixture
def mixed(tmp_path):
    project, outside = tmp_path / "project", tmp_path / "outside"
    write(outside, "secret.env")
    write(project, "app.env")
    write(project, "notes.md", "чисто\n")
    write(project, "yarn.lock", NOISE)
    write(project, "img/a.png", b"\x89PNG\x00")
    write(project, "img/b.png", b"\x89PNG\x00")
    write(project, "dump.sql", "x" * (MAX_FILE_BYTES + 1))
    write(project, "node_modules/lib/x.env")
    (project / "link.env").symlink_to(outside / "secret.env")
    (project / "broken.env").symlink_to(project / "gone.env")
    return project


def notes(report):
    text = format_report(report)
    return text[text.index("Не проверялись:"):]


def test_every_report_says_what_was_not_read_and_why(mixed):
    text = notes(scan(mixed))
    assert "двоичные файлы: 2" in text and "a.png" not in text          # двоичных бывают тысячи: только число
    assert "слишком большие (больше 1 МБ): 1 — dump.sql" in text
    assert "ссылки, ведущие за пределы цели: 1 — link.env" in text
    assert "не удалось прочитать: 1 — broken.env" in text
    assert "lock-файлы, где искались только секреты: 1 — yarn.lock" in text
    assert "node_modules" in text


def test_a_project_where_everything_is_read_has_no_such_lines(tmp_path):
    write(tmp_path, "a.txt", "чисто\n")
    text = format_report(scan(tmp_path))
    for word in ("двоичные", "большие", "ссылки", "прочитать", "lock-файлы", "каталоги"):
        assert word not in text, word


def test_long_lists_of_skipped_files_are_cut(tmp_path):
    for number in range(13):
        write(tmp_path, f"d{number:02}.sql", "x" * (MAX_FILE_BYTES + 1))
    assert "13 — d00.sql" in notes(scan(tmp_path)) and "и ещё 3" in notes(scan(tmp_path))


def test_the_full_list_names_every_file_with_its_outcome(mixed):
    listing = format_files(scan(mixed)).split("\n")
    assert listing[0] == "Файлы:"
    rows = [tuple(part.strip() for part in row.split("  ") if part.strip()) for row in listing[1:]]
    assert rows == [
        ("прочитан", "app.env"),
        ("не прочитан", "broken.env"),
        ("слишком большой", "dump.sql"),
        ("двоичный", "img/a.png"),
        ("двоичный", "img/b.png"),
        ("ссылка наружу", "link.env"),
        ("каталог пропущен", "node_modules/"),
        ("прочитан", "notes.md"),
        ("только секреты", "yarn.lock"),
    ]
    assert SECRET not in "\n".join(listing)


def test_control_characters_in_a_file_name_cannot_forge_report_lines(tmp_path):
    write(tmp_path, "a\nЧувствительных данных не найдено.env")
    report = scan(tmp_path)
    for text in (format_report(report), format_files(report)):
        assert "\nЧувствительных" not in text and "a?Чувствительных" in text


def test_cli_lists_files_only_when_asked(mixed, tmp_path, capsys):
    config = tmp_path / "architect.yaml"
    config.write_text("masking:\n  categories: [secrets]\n", encoding="utf-8")
    main([str(mixed), "--config", str(config)])
    assert "Файлы:" not in capsys.readouterr().out
    main([str(mixed), "--config", str(config), "--list-files"])
    out = capsys.readouterr().out
    assert "Файлы:" in out and "notes.md" in out and SECRET not in out


def test_the_agent_gets_the_summary_but_has_no_way_to_ask_for_the_list(mixed):
    assert set(SCAN.spec["function"]["parameters"]["properties"]) == {"path"}
    result = SCAN.run(mixed, {"path": "."}, Masker({"secrets"})).text
    assert "двоичные файлы: 2" in result and "Файлы:" not in result and "notes.md" not in result and SECRET not in result


def test_a_netrc_file_is_read_and_its_password_found(tmp_path):
    write(tmp_path, ".netrc", f"machine api.example.org\n  login app\n  password {SECRET}\n")
    assert [(f.path, f.line, f.kind) for f in scan(tmp_path).findings] == [(".netrc", 3, "SECRET")]
