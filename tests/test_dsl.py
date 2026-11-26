"""Склейка !include (spec 001, задача 6а, ADR 0007)."""
import pytest

from architect.core.dsl import MAX_DEPTH, DslError, flatten


def write(root, name, text):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_file_without_includes_is_returned_as_is(tmp_path):
    write(tmp_path, "w.dsl", "a\nb\n")
    flat = flatten(tmp_path, "w.dsl")
    assert flat.text == "a\nb\n" and flat.origins == [("w.dsl", 1), ("w.dsl", 2)]


def test_include_is_inlined_in_place_with_origins(tmp_path):
    write(tmp_path, "w.dsl", "model {\n    !include \"parts/m.dsl\"\n}\n")
    write(tmp_path, "parts/m.dsl", "x\ny\n")
    flat = flatten(tmp_path, "w.dsl")
    assert flat.text == "model {\nx\ny\n}\n"
    assert flat.origins == [("w.dsl", 1), ("parts/m.dsl", 1), ("parts/m.dsl", 2), ("w.dsl", 3)]


def test_nested_include_is_relative_to_the_including_file(tmp_path):
    write(tmp_path, "w.dsl", '!include "a/one.dsl"\n')
    write(tmp_path, "a/one.dsl", '!include "two.dsl"\n')      # относительно a/, а не корня
    write(tmp_path, "a/two.dsl", "deep\n")
    flat = flatten(tmp_path, "w.dsl")
    assert flat.text == "deep\n" and flat.origins == [("a/two.dsl", 1)]


def test_unquoted_include_and_trailing_comment(tmp_path):
    write(tmp_path, "w.dsl", '!include c.dsl\n!include "c.dsl"   // подключаем ещё раз\n')
    write(tmp_path, "c.dsl", "c\n")
    assert flatten(tmp_path, "w.dsl").text == "c\nc\n"   # повторное подключение того же файла — не цикл


def test_commented_include_is_left_alone(tmp_path):
    write(tmp_path, "w.dsl", '// !include "x.dsl"\n    // !include "x.dsl"\n')
    assert flatten(tmp_path, "w.dsl").text == '// !include "x.dsl"\n    // !include "x.dsl"\n'


@pytest.mark.parametrize("include, message", [
    ('!include "nope.dsl"', "не найден"),
    ('!include "../outside.dsl"', "вне директории"),
    ('!include "https://example.com/x.dsl"', "удалённые"),
    ('!include "sub"', "каталог"),
    ('!include "notes.md"', "только файлы .dsl"),
])
def test_bad_includes_are_clear_errors(tmp_path, include, message):
    (tmp_path.parent / "outside.dsl").write_text("секрет", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    write(tmp_path, "notes.md", "x")
    write(tmp_path, "w.dsl", include + "\n")
    with pytest.raises(DslError, match=message):
        flatten(tmp_path, "w.dsl")


def test_absolute_path_outside_project_is_refused(tmp_path):
    outside = tmp_path.parent / "abs_outside.dsl"
    outside.write_text("секрет", encoding="utf-8")
    write(tmp_path, "w.dsl", f'!include "{outside}"\n')
    with pytest.raises(DslError, match="вне директории"):
        flatten(tmp_path, "w.dsl")


def test_symlink_escape_is_refused(tmp_path):
    outside = tmp_path.parent / "link_target.dsl"
    outside.write_text("секрет", encoding="utf-8")
    write(tmp_path, "w.dsl", '!include "link.dsl"\n')
    (tmp_path / "link.dsl").symlink_to(outside)
    with pytest.raises(DslError, match="вне директории"):
        flatten(tmp_path, "w.dsl")


def test_cycle_is_detected(tmp_path):
    write(tmp_path, "a.dsl", '!include "b.dsl"\n')
    write(tmp_path, "b.dsl", '!include "a.dsl"\n')
    with pytest.raises(DslError, match="циклический"):
        flatten(tmp_path, "a.dsl")


def test_too_deep_nesting_is_refused(tmp_path):
    for i in range(MAX_DEPTH + 2):
        write(tmp_path, f"f{i}.dsl", f'!include "f{i + 1}.dsl"\n')
    write(tmp_path, f"f{MAX_DEPTH + 2}.dsl", "end\n")
    with pytest.raises(DslError, match="глубже"):
        flatten(tmp_path, "f0.dsl")


@pytest.mark.parametrize("entry", ["nope.dsl", "../x.dsl", "notes.md"])
def test_entry_file_is_validated_too(tmp_path, entry):
    write(tmp_path, "notes.md", "x")
    with pytest.raises(DslError):
        flatten(tmp_path, entry)


# ---- расшифровка номеров строк ----

def test_annotate_maps_line_numbers_and_keeps_answer_verbatim(tmp_path):
    write(tmp_path, "w.dsl", 'a\n!include "p/m.dsl"\nz\n')
    write(tmp_path, "p/m.dsl", "m1\nm2\n")
    flat = flatten(tmp_path, "w.dsl")   # строки: 1 w:1, 2 m:1, 3 m:2, 4 w:3
    answer = 'The destination element "q" does not exist at line 3: u -> q'
    out = flat.annotate(answer)
    assert out.startswith(answer)                       # ответ сервера не тронут
    assert "3 → p/m.dsl:2" in out


def test_annotate_without_line_numbers_returns_answer_unchanged(tmp_path):
    write(tmp_path, "w.dsl", "a\n")
    flat = flatten(tmp_path, "w.dsl")
    assert flat.annotate("OK") == "OK"
    assert flat.annotate("error at line 99") == "error at line 99"   # такой строки нет — не выдумываем
