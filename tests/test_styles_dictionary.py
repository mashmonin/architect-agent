"""Словарь стилей: загрузка и выдача styles.dsl (spec 005, A1)."""
import re
from pathlib import Path

import pytest
import yaml

from architect.core.config import ConfigError
from architect.core.styles import DEFAULT_DICTIONARY, load_dictionary

FIXTURE = Path(__file__).parent / "fixtures" / "style-dictionary.yaml"

GOLDEN = '''\
// Словарь стилей architect-agent (src/architect/defaults/style-dictionary.yaml).
// Подключение: внутри блока views добавьте строку  !include "styles.dsl"
styles {
    // Вид элемента
    element "Person" {
        shape Person
        background #111111
        color #ffffff
    }
    element "Service" {
        shape RoundedBox
        background #222222
        color #ffffff
    }
    element "Store" {
        shape Cylinder
        background #333333
        color #ffffff
    }

    // Статус элемента
    element "Fresh" {
        border solid
        stroke #00aa00
        strokeWidth 5
    }
    element "Done" {
        border solid
        stroke #0000aa
        strokeWidth 5
    }

    // Статус связи
    relationship "Fresh" {
        color #00aa00
        thickness 3
    }
    relationship "Done" {
        color #0000aa
        thickness 3
    }
}
'''


def write(tmp_path, data):
    path = tmp_path / "dictionary.yaml"
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    return path


def fixture_data():
    return yaml.safe_load(FIXTURE.read_text(encoding="utf-8"))


# ---- фиксированная копия: точное содержимое ----

def test_fixture_dictionary_renders_exactly_the_golden_text():
    assert load_dictionary(FIXTURE).render_styles_dsl() == GOLDEN


def test_tags_are_grouped_and_ordered_as_in_the_file():
    d = load_dictionary(FIXTURE)
    assert list(d.kinds) == ["Person", "Service", "Store"]
    assert list(d.statuses) == ["Fresh", "Done"]
    assert d.builtin == ("Element", "Relationship", "Container")
    assert d.tags == ("Person", "Service", "Store", "Fresh", "Done")
    assert d.kinds["Service"].applies == "container"


# ---- настоящий словарь: инварианты, а не список тегов ----

def test_real_dictionary_loads_and_every_tag_is_rendered():
    d = load_dictionary(DEFAULT_DICTIONARY)
    text = d.render_styles_dsl()
    assert d.kinds and d.statuses
    for tag in d.kinds:
        assert f'element "{tag}" {{' in text
    for tag, status in d.statuses.items():
        if status.element:
            assert f'element "{tag}" {{' in text
        if status.relationship:
            assert f'relationship "{tag}" {{' in text


def test_real_dictionary_covers_what_the_sample_model_needs():
    d = load_dictionary(DEFAULT_DICTIONARY)
    containers = [t for t, k in d.kinds.items() if k.applies == "container"]
    assert containers, "нужен хотя бы один вид контейнера"
    assert {"person", "softwareSystem"} <= {k.applies for k in d.kinds.values()}


def test_rendered_text_has_balanced_braces():
    text = load_dictionary(DEFAULT_DICTIONARY).render_styles_dsl()
    assert text.count("{") == text.count("}") and text.startswith("//")


def test_comments_do_not_repeat_the_old_copy_paste_mistake():
    # в образце у связи «Approved» стоял комментарий «Изменяемые связи»; теперь комментарии общие по группам
    text = load_dictionary(DEFAULT_DICTIONARY).render_styles_dsl()
    assert "Изменяемые связи" not in text
    assert "// Статус связи" in text and "// Статус элемента" in text


# ---- правка пользователем ----

def test_a_new_tag_added_to_a_copy_is_rendered_without_code_changes(tmp_path):
    data = fixture_data()
    data["kind"]["Queue"] = {"applies": "container", "style": {"shape": "Pipe", "background": "#444444", "color": "#ffffff"}}
    d = load_dictionary(write(tmp_path, data))
    assert "Queue" in d.tags
    assert 'element "Queue" {' in d.render_styles_dsl() and "shape Pipe" in d.render_styles_dsl()


# ---- ошибки ----

def test_missing_file_is_a_clear_error(tmp_path):
    with pytest.raises(ConfigError, match="не найден"):
        load_dictionary(tmp_path / "nope.yaml")


def test_invalid_yaml_is_a_clear_error(tmp_path):
    path = tmp_path / "bad.yaml"
    path.write_text("kind: [unclosed", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_dictionary(path)


def test_the_same_tag_in_two_groups_is_rejected(tmp_path):
    data = fixture_data()
    data["status"]["Service"] = data["status"]["Fresh"]
    with pytest.raises(ConfigError, match="Service"):
        load_dictionary(write(tmp_path, data))


def test_unknown_applies_is_rejected(tmp_path):
    data = fixture_data()
    data["kind"]["Service"]["applies"] = "deploymentNode"
    with pytest.raises(ConfigError, match="applies"):
        load_dictionary(write(tmp_path, data))


def test_status_without_any_style_is_rejected(tmp_path):
    data = fixture_data()
    data["status"]["Fresh"] = {}
    with pytest.raises(ConfigError, match="Fresh"):
        load_dictionary(write(tmp_path, data))


@pytest.mark.parametrize("bad_tag", ['Bad"Tag', "Bad\nTag", "Bad{Tag", ""])
def test_tag_names_that_could_break_the_dsl_are_rejected(tmp_path, bad_tag):
    data = fixture_data()
    data["kind"][bad_tag] = {"applies": "container", "style": {"shape": "Box"}}
    with pytest.raises(ConfigError):
        load_dictionary(write(tmp_path, data))


@pytest.mark.parametrize("prop,value", [("background", "red; }\nelement"), ("shape bad", "Box"), ("shape", "")])
def test_style_properties_that_could_inject_dsl_are_rejected(tmp_path, prop, value):
    data = fixture_data()
    data["kind"]["Service"]["style"][prop] = value
    with pytest.raises(ConfigError):
        load_dictionary(write(tmp_path, data))


def test_a_section_with_the_wrong_type_is_rejected(tmp_path):
    data = fixture_data()
    data["kind"] = ["Person"]
    with pytest.raises(ConfigError, match="kind"):
        load_dictionary(write(tmp_path, data))


def test_property_names_of_the_real_dictionary_are_plain_words():
    d = load_dictionary(DEFAULT_DICTIONARY)
    for tag in d.kinds.values():
        assert all(re.fullmatch(r"[A-Za-z]+", p) for p in tag.style)
