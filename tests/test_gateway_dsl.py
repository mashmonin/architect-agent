"""Тесты DSL-режима: названия только в строках и комментариях (spec 002, задача 3а, ADR 0006)."""
from architect.core.gateway import _DSL_REGIONS, Masker, Terms

TERMS = Terms(names=["Lavamed", "DoctorAppointment"])


def mask(text, dsl=True):
    return Masker(terms=TERMS).mask(text, dsl=dsl)


def test_identifier_is_kept_name_in_string_is_masked():
    src = 'doctorAppointment = softwareSystem "DoctorAppointment" "Система"'
    assert mask(src) == 'doctorAppointment = softwareSystem "<NAME_1>" "Система"'


def test_references_between_identifiers_are_untouched():
    src = 'doctorAppointment.nginx -> doctorAppointment.backend "Проксирует Lavamed API"'
    assert mask(src) == 'doctorAppointment.nginx -> doctorAppointment.backend "Проксирует <NAME_1> API"'


def test_without_dsl_mode_everything_is_masked_as_before():
    src = 'doctorAppointment = softwareSystem "DoctorAppointment"'
    assert mask(src, dsl=False) == "<NAME_1> = softwareSystem \"<NAME_2>\""


def test_comments_are_masked():
    src = "// Сервис Lavamed\n/* внутренний\n   Lavamed */\n# заметка про Lavamed\nlavamed = person \"x\""
    masked = mask(src)
    assert "Lavamed" not in masked.split("lavamed")[0]  # во всех трёх комментариях
    assert masked.endswith('lavamed = person "x"')      # идентификатор в коде цел


def test_hash_color_in_middle_of_line_is_not_a_comment():
    src = "background #1168bd Lavamed"  # Lavamed здесь — код, не строка
    assert mask(src) == src


def test_slashes_inside_string_do_not_start_a_comment():
    src = 'name "a // b" Lavamed'
    assert mask(src) == src  # Lavamed вне строки и вне комментария — код


def test_escaped_quote_does_not_end_the_string():
    assert mask(r'x "скажи \"Lavamed\" вслух" y') == r'x "скажи \"<NAME_1>\" вслух" y'


def test_escaped_backslash_before_closing_quote_ends_the_string():
    # "a\\" — строка с обратным слэшем; Lavamed после неё — уже код
    src = r'x "a\\" Lavamed'
    assert mask(src) == src


def test_triple_quoted_block_spanning_lines():
    src = 'd = """\nО системе Lavamed\nи DoctorAppointment\n"""\n'
    assert mask(src) == 'd = """\nО системе <NAME_1>\nи <NAME_2>\n"""\n'


def test_unterminated_string_is_masked_to_end_of_line_fail_closed():
    assert mask('x "Lavamed oops\nlavamed = y') == 'x "<NAME_1> oops\nlavamed = y'


def test_case_insensitive_inside_strings():
    assert mask('a "LAVAMED"') == 'a "<NAME_1>"'


def test_detectors_still_work_outside_strings_in_dsl_mode():
    src = "contact ivan@lavamed.ru and 10.0.0.1"
    assert mask(src) == "contact <EMAIL_1> and <IP_1>"


def test_dsl_mode_round_trip_and_idempotent():
    src = 'lavamed = softwareSystem "Lavamed" "см. // и Lavamed"\n// про Lavamed\n'
    m = Masker(terms=TERMS)
    masked = m.mask(src, dsl=True)
    assert m.mask(masked, dsl=True) == masked
    assert m.unmask(masked) == src


SAMPLE = '''workspace "Lavamed" "Информационная система клиники Lavamed" {
    !identifiers hierarchical
    model {
        // Сервис записи Lavamed
        doctorAppointment = softwareSystem "DoctorAppointment" "Описание" {
            backend = container "Backend" "Работает в Lavamed" "Java"
        }
        doctorAppointment.backend -> doctorAppointment.backend "вызывает DoctorAppointment" "HTTP"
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
    leftovers = [r.group() for r in _DSL_REGIONS.finditer(masked) if "lavamed" in r.group().lower()
                 or "doctorappointment" in r.group().lower()]
    assert leftovers == []
