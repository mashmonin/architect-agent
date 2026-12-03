"""spec 010: какие файлы в `structurizr/` созданы агентом."""
import os

import pytest

from architect.core.clean import KEPT, MARKED, MARKER, UNMARKED, CleanError, find_files

MODEL = ["workspace.dsl", "styles.dsl", "domains/shop/model.dsl", "domains/shop/view.dsl"]


def write(project, path, text="x\n"):
    target = project / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(text.encode() if isinstance(text, str) else text)
    return target


def make_model(project, marked=True):
    for name in MODEL:
        write(project, f"structurizr/{name}", (f"{MARKER}\n" if marked else "") + "content\n")


def groups(project):
    return {item.path.removeprefix("structurizr/"): item.group for item in find_files(project)}


def test_no_folder_means_nothing_to_remove(tmp_path):
    assert find_files(tmp_path) == []


def test_empty_folder(tmp_path):
    (tmp_path / "structurizr" / "domains").mkdir(parents=True)
    assert find_files(tmp_path) == []


def test_marked_model_and_viewer_files_belong_to_the_agent(tmp_path):
    make_model(tmp_path)
    write(tmp_path, "structurizr/workspace.json", "{}")
    write(tmp_path, "structurizr/.structurizr/1/index", "i")
    assert groups(tmp_path) == {name: MARKED for name in MODEL + ["workspace.json", ".structurizr/1/index"]}


def test_model_without_a_marker_needs_a_separate_confirmation(tmp_path):
    make_model(tmp_path, marked=False)
    write(tmp_path, "structurizr/workspace.json", "{}")
    assert set(groups(tmp_path).values()) == {UNMARKED}


@pytest.mark.parametrize("first", [f"{MARKER}\r\n", f"﻿{MARKER}\n", f"{MARKER}   \n", MARKER])
def test_marker_survives_line_endings_and_bom(tmp_path, first):
    write(tmp_path, "structurizr/styles.dsl", first)
    assert groups(tmp_path) == {"styles.dsl": MARKED}


@pytest.mark.parametrize("text", [
    "",
    f"workspace {{\n{MARKER}\n}}\n",     # метка не в первой строке
    f"{MARKER} и ещё что-то\n",
    f"  {MARKER}\n",
    b"\x00\x01\x02",
])
def test_only_an_exact_first_line_is_a_marker(tmp_path, text):
    write(tmp_path, "structurizr/styles.dsl", text)
    assert groups(tmp_path) == {"styles.dsl": UNMARKED}


@pytest.mark.parametrize("name", [
    "notes.md", "extra.dsl", "domains/shop/extra.dsl", "domains/model.dsl", "domains/shop/sub/model.dsl",
    "docs/workspace.dsl", "domains/shop/workspace.json", ".structurizr", "workspace.dsl.bak", ".DS_Store",
])
def test_other_files_are_kept_even_with_the_marker(tmp_path, name):
    make_model(tmp_path)
    write(tmp_path, f"structurizr/{name}", f"{MARKER}\n")
    assert groups(tmp_path)[name] == KEPT


def test_viewer_files_without_a_model_need_a_separate_confirmation(tmp_path):
    write(tmp_path, "structurizr/workspace.json", "{}")
    assert groups(tmp_path) == {"workspace.json": UNMARKED}


def test_viewer_files_follow_workspace_dsl_not_other_files(tmp_path):
    make_model(tmp_path)
    write(tmp_path, "structurizr/workspace.dsl", "workspace {}\n")   # написан заново вручную
    write(tmp_path, "structurizr/workspace.json", "{}")
    result = groups(tmp_path)
    assert result["workspace.dsl"] == UNMARKED and result["workspace.json"] == UNMARKED
    assert result["styles.dsl"] == MARKED


def test_nothing_outside_the_folder_is_listed(tmp_path):
    write(tmp_path, "workspace.dsl", f"{MARKER}\n")
    write(tmp_path, "structurizr.old/workspace.dsl", f"{MARKER}\n")
    write(tmp_path, ".mcp.json", "{}")
    make_model(tmp_path)
    assert all(item.path.startswith("structurizr/") for item in find_files(tmp_path))
    assert len(find_files(tmp_path)) == len(MODEL)


def test_links_are_kept_and_not_followed(tmp_path):
    outside = tmp_path / "outside"
    write(outside, "shop/model.dsl", f"{MARKER}\n")
    secret = write(outside, "real.dsl", f"{MARKER}\n")
    project = tmp_path / "project"
    (project / "structurizr").mkdir(parents=True)
    (project / "structurizr" / "domains").symlink_to(outside, target_is_directory=True)
    (project / "structurizr" / "styles.dsl").symlink_to(secret)
    (project / "structurizr" / "workspace.dsl").symlink_to(project / "missing")
    assert groups(project) == {"domains": KEPT, "styles.dsl": KEPT, "workspace.dsl": KEPT}


def test_folder_that_is_a_link_is_refused(tmp_path):
    make_model(tmp_path / "elsewhere")
    project = tmp_path / "project"
    project.mkdir()
    (project / "structurizr").symlink_to(tmp_path / "elsewhere" / "structurizr", target_is_directory=True)
    with pytest.raises(CleanError):
        find_files(project)


def test_file_instead_of_folder_is_refused(tmp_path):
    write(tmp_path, "structurizr", "text")
    with pytest.raises(CleanError):
        find_files(tmp_path)


def test_special_file_is_kept_and_not_opened(tmp_path):
    (tmp_path / "structurizr").mkdir()
    os.mkfifo(tmp_path / "structurizr" / "styles.dsl")
    assert groups(tmp_path) == {"styles.dsl": KEPT}


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0, reason="права не действуют")
def test_unreadable_folder_is_refused(tmp_path):
    make_model(tmp_path)
    folder = tmp_path / "structurizr" / "domains"
    folder.chmod(0)
    try:
        with pytest.raises(CleanError):
            find_files(tmp_path)
    finally:
        folder.chmod(0o755)


def test_listing_changes_nothing(tmp_path):
    make_model(tmp_path)
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    find_files(tmp_path)
    assert {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == before
