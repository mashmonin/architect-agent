"""Словарь стилей схем: загрузка и выдача styles.dsl (spec 005, ADR 0017).

Словарь — данные (`defaults/style-dictionary.yaml`), а не код: конкретных тегов здесь нет.
"""
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from architect.core.config import PACKAGE_DIR, ConfigError

DEFAULT_DICTIONARY = PACKAGE_DIR / "defaults" / "style-dictionary.yaml"
APPLIES = ("person", "softwareSystem", "container")

# Всё, что попадает в styles.dsl, проходит проверку формы: иначе значение со скобкой или переводом строки
# сломает или подменит DSL (словарь правит пользователь).
_TAG = re.compile(r'[^"{}\r\n]+')
_PROPERTY = re.compile(r"[A-Za-z]+")
_VALUE = re.compile(r"[#\w.-]+")

HEADER = ("// Словарь стилей architect-agent (src/architect/defaults/style-dictionary.yaml).\n"
          '// Подключение: внутри блока views добавьте строку  !include "styles.dsl"\n')


@dataclass(frozen=True)
class KindTag:
    applies: str
    style: dict


@dataclass(frozen=True)
class StatusTag:
    element: dict = field(default_factory=dict)
    relationship: dict = field(default_factory=dict)


@dataclass(frozen=True)
class StyleDictionary:
    kinds: dict          # тег вида -> KindTag
    statuses: dict       # тег статуса -> StatusTag
    builtin: tuple       # теги Structurizr по умолчанию: разрешены, не проверяются

    @property
    def tags(self) -> tuple:
        """Теги словаря (без builtin) в порядке файла: сначала виды, потом статусы."""
        return (*self.kinds, *self.statuses)

    def render_styles_dsl(self) -> str:
        out = [HEADER, "styles {\n", "    // Вид элемента\n"]
        for tag, kind in self.kinds.items():
            out.append(_block("element", tag, kind.style))
        elements = [(t, s.element) for t, s in self.statuses.items() if s.element]
        if elements:
            out.append("\n    // Статус элемента\n")
            out += [_block("element", t, style) for t, style in elements]
        relationships = [(t, s.relationship) for t, s in self.statuses.items() if s.relationship]
        if relationships:
            out.append("\n    // Статус связи\n")
            out += [_block("relationship", t, style) for t, style in relationships]
        out.append("}\n")
        return "".join(out)


def _block(kind, tag, style) -> str:
    lines = "".join(f"        {name} {value}\n" for name, value in style.items())
    return f'    {kind} "{tag}" {{\n{lines}    }}\n'


def load_dictionary(path=DEFAULT_DICTIONARY) -> StyleDictionary:
    path = Path(path)
    if not path.is_file():
        raise ConfigError(f"Словарь стилей не найден: {path}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        raise ConfigError(f"Словарь стилей {path.name}: некорректный YAML ({e})") from None
    if not isinstance(data, dict):
        raise ConfigError(f"Словарь стилей {path.name}: ожидается словарь верхнего уровня (kind, status, builtin)")

    kinds, statuses = {}, {}
    for tag, entry in _section(data, "kind").items():
        _check_tag(tag)
        if not isinstance(entry, dict) or entry.get("applies") not in APPLIES:
            raise ConfigError(f"Словарь стилей, kind «{tag}»: applies должен быть одним из {', '.join(APPLIES)}")
        kinds[tag] = KindTag(entry["applies"], _style(tag, entry.get("style")))
    for tag, entry in _section(data, "status").items():
        _check_tag(tag)
        if not isinstance(entry, dict):
            raise ConfigError(f"Словарь стилей, status «{tag}»: ожидается словарь с element и/или relationship")
        status = StatusTag(_style(tag, entry.get("element"), required=False), _style(tag, entry.get("relationship"), required=False))
        if not status.element and not status.relationship:
            raise ConfigError(f"Словарь стилей, status «{tag}»: нужен стиль element или relationship")
        statuses[tag] = status

    duplicates = sorted(set(kinds) & set(statuses))
    if duplicates:
        raise ConfigError("Словарь стилей: тег в двух группах сразу: " + ", ".join(duplicates))
    builtin = data.get("builtin", [])
    if not isinstance(builtin, list) or not all(isinstance(t, str) for t in builtin):
        raise ConfigError("Словарь стилей: builtin должен быть списком строк")
    for tag in builtin:
        _check_tag(tag)
    return StyleDictionary(kinds, statuses, tuple(builtin))


def _section(data, name) -> dict:
    section = data.get(name, {})
    if not isinstance(section, dict):
        raise ConfigError(f"Словарь стилей: раздел {name} должен быть словарём «тег: описание»")
    return section


def _check_tag(tag):
    if not isinstance(tag, str) or not _TAG.fullmatch(tag):
        raise ConfigError(f"Словарь стилей: недопустимое имя тега {tag!r} (не пустое, без кавычек, скобок и переводов строк)")


def _style(tag, style, required=True) -> dict:
    if style is None and not required:
        return {}
    if not isinstance(style, dict) or (required and not style):
        raise ConfigError(f"Словарь стилей, «{tag}»: нужен непустой словарь свойств стиля")
    result = {}
    for name, value in style.items():
        text = str(value)
        if not _PROPERTY.fullmatch(str(name)) or not _VALUE.fullmatch(text):
            raise ConfigError(f"Словарь стилей, «{tag}»: недопустимое свойство {name!r}: {value!r}")
        result[str(name)] = text
    return result
