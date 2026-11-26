"""Тесты DSL-режима: названия только в строках и комментариях (spec 002, задача 3а, ADR 0006)."""
from architect.core.gateway import _DSL_REGIONS, Masker, Terms

TERMS = Terms(names=["Zorblax", "ZorblaxPortal"])


def mask(text, dsl=True):
    return Masker(terms=TERMS).mask(text, dsl=dsl)


def test_identifier_is_kept_name_in_string_is_masked():
    src = 'zorblaxPortal = softwareSystem "ZorblaxPortal" "Система"'
    assert mask(src) == 'zorblaxPortal = softwareSystem "<NAME_1>" "Система"'


def test_references_between_identifiers_are_untouched():
    src = 'zorblaxPortal.nginx -> zorblaxPortal.backend "Проксирует Zorblax API"'
    assert mask(src) == 'zorblaxPortal.nginx -> zorblaxPortal.backend "Проксирует <NAME_1> API"'


def test_without_dsl_mode_everything_is_masked_as_before():
    src = 'zorblaxPortal = softwareSystem "ZorblaxPortal"'
    assert mask(src, dsl=False) == "<NAME_1> = softwareSystem \"<NAME_2>\""


def test_comments_are_masked():
    src = "// Сервис Zorblax\n/* внутренний\n   Zorblax */\n# заметка про Zorblax\nzorblax = person \"x\""
    masked = mask(src)
    assert "Zorblax" not in masked.split("zorblax")[0]  # во всех трёх комментариях
    assert masked.endswith('zorblax = person "x"')      # идентификатор в коде цел


def test_hash_color_in_middle_of_line_is_not_a_comment():
    src = "background #1168bd Zorblax"  # Zorblax здесь — код, не строка
    assert mask(src) == src


def test_slashes_inside_string_do_not_start_a_comment():
    src = 'name "a // b" Zorblax'
    assert mask(src) == src  # Zorblax вне строки и вне комментария — код


def test_escaped_quote_does_not_end_the_string():
    assert mask(r'x "скажи \"Zorblax\" вслух" y') == r'x "скажи \"<NAME_1>\" вслух" y'


def test_escaped_backslash_before_closing_quote_ends_the_string():
    # "a\\" — строка с обратным слэшем; Zorblax после неё — уже код
    src = r'x "a\\" Zorblax'
    assert mask(src) == src


def test_triple_quoted_block_spanning_lines():
    src = 'd = """\nО системе Zorblax\nи ZorblaxPortal\n"""\n'
    assert mask(src) == 'd = """\nО системе <NAME_1>\nи <NAME_2>\n"""\n'


def test_unterminated_string_is_masked_to_end_of_line_fail_closed():
    assert mask('x "Zorblax oops\nzorblax = y') == 'x "<NAME_1> oops\nzorblax = y'


def test_case_insensitive_inside_strings():
    assert mask('a "ZORBLAX"') == 'a "<NAME_1>"'


def test_detectors_still_work_outside_strings_in_dsl_mode():
    src = "contact ivan@zorblax.example and 10.0.0.1"
    assert mask(src) == "contact <EMAIL_1> and <IP_1>"


def test_dsl_mode_round_trip_and_idempotent():
    src = 'zorblax = softwareSystem "Zorblax" "см. // и Zorblax"\n// про Zorblax\n'
    m = Masker(terms=TERMS)
    masked = m.mask(src, dsl=True)
    assert m.mask(masked, dsl=True) == masked
    assert m.unmask(masked) == src


SAMPLE = '''workspace "Zorblax" "Информационная система клиники Zorblax" {
    !identifiers hierarchical
    model {
        // Сервис записи Zorblax
        zorblaxPortal = softwareSystem "ZorblaxPortal" "Описание" {
            backend = container "Backend" "Работает в Zorblax" "Java"
        }
        zorblaxPortal.backend -> zorblaxPortal.backend "вызывает ZorblaxPortal" "HTTP"
    }
    views {
        styles { element "Person" { background #1168bd } }
    }
}
'''


def _code_skeleton(text):
    """Код без строк и комментариев — то, что DSL-режим менять не имеет права."""
    return _DSL_REGIONS.sub("", text)


def test_code_skeleton_is_identical_after_masking():
    masked = mask(SAMPLE)
    assert _code_skeleton(masked) == _code_skeleton(SAMPLE)
    # а вот внутри строк и комментариев названий не осталось
    leftovers = [r.group() for r in _DSL_REGIONS.finditer(masked) if "zorblax" in r.group().lower()
                 or "zorblaxportal" in r.group().lower()]
    assert leftovers == []
