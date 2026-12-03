"""Пометка empty: что в файле явно не заполнено (spec 007, задача 9)."""
import yaml

from architect.core.structure import compose_structure, config_yaml_structure, env_structure, properties_structure


def test_yaml_marks_explicitly_empty_settings():
    text = """app:
  update-check:
    url:
    mirror: ""
    interval: 10
    hosts: []
    options: {}
  zero: 0
  flag: false
  word: "null-like"
  by-env: ${URL:}
db:
  password:
  token: ""
items:
  - name: ""
  - name: filled
"""
    document = yaml.safe_load(config_yaml_structure(text))["documents"][0]
    assert document["empty"] == ["app.update-check.url", "app.update-check.mirror", "app.update-check.hosts",
                                 "app.update-check.options"]


def test_properties_and_env_mark_empty_values():
    assert yaml.safe_load(properties_structure("a.url=\nb.url = x\nc.password=\n"))["empty"] == ["a.url"]
    text = "A_URL=\nB_URL=\"\"\nC_URL=x\nD_PASSWORD=\nE_URL=\"\n\"\n"
    assert yaml.safe_load(env_structure(text))["empty"] == ["A_URL", "B_URL"]


def test_compose_distinguishes_empty_from_inherited():
    text = """services:
  a:
    environment:
      - EMPTY_URL=
      - INHERITED_URL
      - FILLED_URL=x
      - DB_PASSWORD=
  b:
    environment:
      EMPTY_URL: ""
      INHERITED_URL:
"""
    services = yaml.safe_load(compose_structure(text))["services"]
    assert services["a"]["empty"] == ["EMPTY_URL"] and services["b"]["empty"] == ["EMPTY_URL"]


def test_nothing_is_marked_when_everything_is_filled():
    assert "empty" not in config_yaml_structure("a: 1\n") and "empty" not in env_structure("A=1\n")
