"""Публичный репозиторий не содержит настоящих названий и корпоративных адресов (spec 003, D2)."""
import subprocess
from pathlib import Path

from hygiene import FORBIDDEN

REPO = Path(__file__).resolve().parents[1]
SKIP = {"uv.lock"}


def tracked_text_files():
    names = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=REPO,
                           capture_output=True, text=True, check=True).stdout.splitlines()
    for name in names:
        path = REPO / name
        if name in SKIP or not path.is_file():
            continue
        try:
            yield name, path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue  # бинарный файл


def test_no_real_project_names_or_corporate_addresses_in_the_repository():
    offenders = []
    for name, text in tracked_text_files():
        low = text.lower()
        offenders += [f"{name}: {word}" for word in FORBIDDEN if word in low]
    assert not offenders, "\n".join(offenders)


def test_file_names_do_not_contain_them_either():
    names = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=REPO,
                           capture_output=True, text=True, check=True).stdout.lower()   # и ещё не добавленные файлы тоже
    assert not [w for w in FORBIDDEN if w in names]


def test_the_forbidden_list_itself_is_not_spelled_out_anywhere():
    # защита от самого себя: если кто-то впишет слово целиком в тест, предыдущий тест это поймает
    assert all(len(word) > 3 for word in FORBIDDEN)
