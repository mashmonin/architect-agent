"""Загрузка .env и образец .env.example (spec 003, задача C1, ADR 0013)."""
import os
import re
from pathlib import Path

import pytest

from architect.cli.env import load_env

REPO = Path(__file__).resolve().parents[1]


def write(tmp_path, text, name=".env"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_loads_plain_quoted_and_exported_values(tmp_path, monkeypatch):
    for name in ("A", "B", "C", "D"):
        monkeypatch.delenv(name, raising=False)
    loaded = load_env([write(tmp_path, "# комментарий\n\nA=1\nexport B='два'\nC=\"три\"\nD=x=y\n")])
    assert (os.environ["A"], os.environ["B"], os.environ["C"], os.environ["D"]) == ("1", "два", "три", "x=y")
    assert sorted(loaded) == ["A", "B", "C", "D"]


def test_never_overrides_what_is_already_in_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("KEEP", "из окружения")
    load_env([write(tmp_path, "KEEP=из файла\n")])
    assert os.environ["KEEP"] == "из окружения"


def test_missing_file_and_garbage_lines_are_ignored(tmp_path, monkeypatch):
    monkeypatch.delenv("OK", raising=False)
    assert load_env([tmp_path / "нет.env"]) == []
    load_env([write(tmp_path, "мусор без равно\n=нет имени\nOK=1\n1BAD=2\n")])
    assert os.environ["OK"] == "1" and "1BAD" not in os.environ


def test_earlier_file_wins_over_later(tmp_path, monkeypatch):
    monkeypatch.delenv("DUP", raising=False)
    load_env([write(tmp_path, "DUP=первый\n", ".env"), write(tmp_path, "DUP=второй\n", "other.env")])
    assert os.environ["DUP"] == "первый"


def test_prints_nothing_and_returns_only_names(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("SECRET_NAME_KEY", raising=False)
    loaded = load_env([write(tmp_path, "SECRET_NAME_KEY=Sup3rS3cretValue\n")])
    out = capsys.readouterr()
    assert loaded == ["SECRET_NAME_KEY"] and "Sup3rS3cretValue" not in out.out + out.err + repr(loaded)


# ---- образец ----

def example_lines():
    return [l.strip() for l in (REPO / ".env.example").read_text(encoding="utf-8").splitlines()]


def test_env_example_lists_provider_variables_with_empty_values_only():
    names = []
    for line in example_lines():
        if not line or line.startswith("#"):
            continue
        name, _, value = line.partition("=")
        assert re.fullmatch(r"[A-Z][A-Z0-9_]*", name) and value == "", f"в образце не должно быть значений: {name}"
        names.append(name)
    assert {"OPENROUTER_API_KEY", "ANTHROPIC_API_KEY"} <= set(names)


def test_env_is_ignored_by_git_but_the_example_is_not():
    ignored = (REPO / ".gitignore").read_text(encoding="utf-8").split()
    assert ".env" in ignored and ".env.example" not in ignored
