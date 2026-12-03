"""Особые записи (spec 008) не должны зависать на неудобном тексте: иначе встанут scan, маскирование и guard.

Линейный разбор укладывается в доли секунды; квадратичный на этих размерах работает десятки секунд,
поэтому запас по времени большой и тест не зависит от скорости машины.
"""
import time

import pytest

from architect.core.gateway import find

SIZE, LIMIT_SECONDS = 100_000, 5


@pytest.mark.parametrize("prefix, unit", [
    ("", "curl x "), ("", "curl -u "), ("curl -", "u"), ("", 'curl -u "a '),
    ("<password>", " "), ("", "<password>x "), ("", "<password a"),
    ("", "${a:b"), ("", "pwd:${a:b"),
    ("", "--password "), ("", "password=a "), ("", "password: |\n"), ("", "authorization:basic "),
    ("", "-----BEGIN PRIVATE KEY-----\n"), ("", "-----BEGIN "), ("", "password=\n"), ("password:", " \n"),
    ("", "machine "), ("machine", " \n"), ("", "machine a login b password c "), ("machine ", "a"),
    ("", "a.internal."), ("org.", "a.internal.b."), ("x.corp", ".a"),
])
def test_repetitive_text_is_processed_quickly(prefix, unit):
    text = prefix + unit * (SIZE // len(unit))
    start = time.perf_counter()
    find(text, {"secrets"})
    assert time.perf_counter() - start < LIMIT_SECONDS


def test_many_netrc_entries_on_one_very_long_line_are_processed_quickly():
    text = " " * 200_000 + "machine a login b password c " * 30_000
    start = time.perf_counter()
    assert len(find(text, {"secrets"})) == 30_000
    assert time.perf_counter() - start < LIMIT_SECONDS
