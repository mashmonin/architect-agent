"""Маскирование чувствительных данных (spec 002, ADR 0005).

find() возвращает позиции чувствительных фрагментов; Masker заменяет их заглушками
(<EMAIL_1>) и возвращает исходные значения обратно (mask / unmask).

Это best-effort: шаблоны находят типовые форматы, но не дают гарантии.
Названия систем и ФИО шаблонами не найти — для них словарь masking.local.yaml (класс Terms).
"""
import base64
import bisect
import re
from dataclasses import dataclass
from pathlib import Path

import yaml


# категории из architect.yaml -> какие виды данных в них входят
CATEGORIES = {
    "secrets": ("SECRET",),
    "personal": ("EMAIL", "PHONE", "PERSON"),
    "infrastructure": ("URL", "HOST", "IP"),
    "names": ("NAME",),
}
ALL_CATEGORIES = frozenset(CATEGORIES)
_KIND_CATEGORY = {kind: cat for cat, kinds in CATEGORIES.items() for kind in kinds}

# при совпадении диапазонов побеждает вид с меньшим номером
_PRIORITY = {"SECRET": 0, "URL": 1, "EMAIL": 2, "HOST": 3, "IP": 4, "PHONE": 5, "PERSON": 6, "NAME": 7}


@dataclass(frozen=True)
class Match:
    """Найденный фрагмент. Само значение не хранится (и не попадёт в repr/логи)."""
    kind: str
    start: int
    end: int

    @property
    def category(self):
        return _KIND_CATEGORY[self.kind]


# ---- секреты ----
_SECRET_WORDS = (r"password|passwd|passphrase|pwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key"
                 r"|signing[_-]?key|encryption[_-]?key|credentials?")
# «pass» — только отдельной частью имени (DB_PASS, mail.pass), не в словах bypass и compass и не в on_pass («при успехе»)
_SENSITIVE_KEY = rf"[\w.-]*(?:{_SECRET_WORDS}|(?<=[_.-])(?<!\bon[_.-])pass)"
# значение не должно быть уже заглушкой (<...>) или переменной (${...}) — так маскирование идемпотентно
_VALUE = r"[^\s\"',;}\]<$][^\s\"',;}\]]*"


# ключ=значение: отдельный детектор, потому что литерал нужно отличать от ссылки на значение в коде
# в кавычках значение длится до такой же кавычки; вторая ветка — когда обратная косая перед кавычкой не экранирует её
_DOUBLE_QUOTED = r'"(?P<dq>(?:[^"\\\n]|\\.)+|[^"\n]+)"'
_SINGLE_QUOTED = r"'(?P<sq>(?:''|[^'\\\n]|\\.)+|[^'\n]+)'"
_KEY_VALUE = re.compile(
    rf"(?i)(?<![\w.-])(?<!\$\{{)(?P<key>{_SENSITIVE_KEY})[\"']?\s*[:=]\s*"
    rf"(?:{_DOUBLE_QUOTED}|{_SINGLE_QUOTED}|(?P<plain>{_VALUE}))")
# строка «ключ — значение»: перед ключом только отступ, пункт списка или export
_LINE_PREFIX = re.compile(r"[ \t]*(?:-[ \t]+)?(?:export[ \t]+)?[\"']?")
_COMMENT = re.compile(r"[ \t]#")
_INDENT = re.compile(r"[ \t]*(?:-[ \t]+)?")                                  # колонка ключа
# блок YAML: password: |  — значение лежит на следующих строках с большим отступом
_BLOCK = re.compile(
    rf"(?im)^(?P<indent>[ \t]*(?:-[ \t]+)?)[\"']?{_SENSITIVE_KEY}[\"']?[ \t]*:[ \t]*[|>][0-9+-]*(?:[ \t]+#[^\n]*)?[ \t\r]*$")
_BLOCK_HEADER = re.compile(r"[|>][0-9+-]*")
_REFERENCE = re.compile(r"<[^<>\n]*>|\$\{[^}\n]*\}|\$\w+")                 # заглушка или переменная — не значение
_NOT_A_VALUE = {"none", "null", "nil", "true", "false", "undefined", "nan"}
_DOTTED_CHAIN = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+")      # os.environ.get, self.token, config.db.password
_SENSITIVE_WORD = re.compile(rf"(?i)(?:{_SECRET_WORDS})")
_ENV_NAME = re.compile(r"[A-Z][A-Z_]{2,}")                            # "ZAI_API_KEY": имя переменной окружения, не значение
CODE_SUFFIXES = {".py", ".go", ".js", ".jsx", ".ts", ".tsx", ".java", ".kt", ".rs", ".c", ".h", ".cc", ".cpp", ".cs", ".rb",
                 ".php", ".swift", ".scala"}


def is_code_file(path) -> bool:
    """Файл с исходным кодом: в нём секрет-литерал всегда в кавычках, а голое «имя = значение» — ссылка на переменную."""
    return Path(path).suffix.lower() in CODE_SUFFIXES


def _is_literal(key, quoted, plain, code):
    """Это значение-литерал (возможный секрет) или ссылка на значение в коде?"""
    if quoted is not None:
        value = quoted.strip()
        if not value or value[0] in "<$" or "{" in value or "}" in value or "%s" in value or "%(" in value:
            return False  # заглушка, переменная, формат-строка
        if _ENV_NAME.fullmatch(value) or _SENSITIVE_WORD.fullmatch(value):
            return False  # имя переменной окружения или просто слово «password»/«token»: это название, не значение
        return True
    if code:
        return False  # в коде без кавычек стоит ссылка на переменную или выражение
    value = plain.strip().rstrip(",;")
    if value.lower() in _NOT_A_VALUE or (value.isdigit() and len(value) <= 2):
        return False
    squash = lambda t: t.lower().replace("_", "").replace("-", "")
    if squash(value) == squash(key.rsplit(".", 1)[-1]):
        return False  # api_key=api_key
    if any(ch in value for ch in "()[]") or _DOTTED_CHAIN.fullmatch(value.split("(")[0]):
        return False  # вызов, индексация, цепочка атрибутов
    return True


def _key_value_matches(text, code, lines):
    """lines — текст из строк «ключ — значение» (не код и не DSL): там значение без кавычек длится до конца строки."""
    position = 0
    while m := _KEY_VALUE.search(text, position):
        group = next(g for g in ("dq", "sq", "plain") if m.group(g) is not None)
        if _is_next_setting(text, m, m.start(group)):
            position = m.end("key")  # не пропустить секрет в этой следующей строке
            continue
        position = m.end()
        quoted = None if group == "plain" else m.group(group)
        if not _is_literal(m.group("key"), quoted, m.group("plain"), code):
            continue
        start, end = m.span(group)
        if lines and group == "plain" and _starts_the_line(text, m):
            if _BLOCK_HEADER.fullmatch(m.group("plain")):
                continue  # это начало блока YAML, само значение найдёт _block_matches
            end = _end_of_value(text, start)
        yield Match("SECRET", start, end)


def _is_next_setting(text, m, value_start):
    """«password=» без значения: строка без отступа вправо — следующая настройка, а не значение."""
    if text.find("\n", m.end("key"), value_start) < 0:
        return False
    key_line = text.rfind("\n", 0, m.start("key")) + 1
    value_line = text.rfind("\n", 0, value_start) + 1
    column = _INDENT.match(text, key_line).end() - key_line
    line = text[value_line:value_start]
    return len(line) - len(line.lstrip()) <= column


def _starts_the_line(text, m):
    if m.group("key").startswith("-"):
        return False  # --password=x: флаг команды
    line_start = text.rfind("\n", 0, m.start("key")) + 1
    return _LINE_PREFIX.fullmatch(text, line_start, m.start("key")) is not None


def _end_of_value(text, start):
    end = text.find("\n", start)
    end = len(text) if end < 0 else end
    comment = _COMMENT.search(text, start, end)
    end = comment.start() if comment else end
    return start + len(text[start:end].rstrip())


def _block_matches(text):
    for header in _BLOCK.finditer(text):
        column, position = len(header.group("indent")), header.end() + 1
        first = last = None
        while position < len(text):
            end = text.find("\n", position)
            end = len(text) if end < 0 else end
            line = text[position:end].rstrip()
            if line:
                indent = len(line) - len(line.lstrip())
                if indent <= column:
                    break
                first = position + indent if first is None else first
                last = position + len(line)
            position = end + 1
        if first is not None and not _REFERENCE.fullmatch(text, first, last):
            yield Match("SECRET", first, last)


# приватный ключ: от BEGIN до ближайшего END. Одним шаблоном «BEGIN.*?END» время росло квадратично на BEGIN без END
_PEM_MARKER = re.compile(r"-----(?P<edge>BEGIN|END) [A-Z ]*PRIVATE KEY-----")


def _private_key_matches(text):
    opened = None
    for m in _PEM_MARKER.finditer(text):
        if m.group("edge") == "BEGIN":
            opened = m.start() if opened is None else opened
        elif opened is not None:
            yield Match("SECRET", opened, m.end())
            opened = None


# ---- особые записи (spec 008, группа C) ----
# значение по умолчанию: ${ИМЯ:значение}, ${ИМЯ:-значение}; :? и :+ — сообщение и замена, не значение
# значение не заходит в следующее «${»: иначе на незакрытых скобках время растёт квадратично
_DEFAULT = r"\$\{(?P<name>[\w.-]+):(?:[-=]|(?![-=?+]))(?P<v>[^}\s$<{](?:(?!\$\{)[^}\s])*)\}"
_NAMED_DEFAULT = re.compile(_DEFAULT)
_KEYED_DEFAULT = re.compile(rf"(?i)(?<![\w.-]){_SENSITIVE_KEY}[\"']?[ \t]*[:=][ \t]*[\"']?{_DEFAULT}")
_SUBSTRING = re.compile(r"\d{1,2}(?::\d{1,3})?")                              # ${TOKEN:0:8}
# пробелы вокруг значения срезаются в коде: соседние повторы в шаблоне давали бы квадратичный перебор
_XML = re.compile(r"<(?P<tag>[A-Za-z_][\w.:-]*)(?:[ \t][^<>\n]*)?>(?P<v>[^<>\n]+)</(?P=tag)>")
_FLAG = re.compile(rf"""(?i)(?<![\w-])--(?P<key>{_SENSITIVE_KEY})[ \t]+"""
                   rf"""(?:"(?P<dq>[^"\n]+)"|'(?P<sq>[^'\n]+)'|(?P<plain>[^\s"'<$-][^\s"']*))""")
_NOT_AFTER_FLAG = ("/", "./", "../", "~", "id=")                                # путь к файлу; docker --secret id=…
# curl разбирается за один проход: перенос строки с «\\», конец команды, слово curl и ключ пользователя
_CURL = re.compile(r"""(?P<cont>\\\r?\n)|(?P<stop>[\n|])|(?P<curl>\bcurl\b)"""
                   r"""|(?<!\S)(?:-[A-Za-tv-z]*u[ \t]*|--user(?:[ \t]+|=))"""
                   r"""(?:"[^"\s:]+:(?P<dq>[^"\n$<{][^"\n]*)"|'[^'\s:]+:(?P<sq>[^'\n$<{][^'\n]*)'"""
                   r"""|[^\s:"']+:(?P<plain>[^\s"'$<{][^\s"']*))""")
_BASIC = re.compile(r"""(?i)\bAuthorization["']?[ \t]*[:=][ \t]*["']?Basic[ \t]+(?P<v>[A-Za-z0-9+/]{8,}={0,2})""")


_AFTER_VALUE = ".,:;)`"                                                          # знаки текста и разметки после значения
_PLACEHOLDER_WORD = re.compile(r"[А-Яа-яЁё]+")                                  # русское слово на месте пароля — подсказка из документации


# .netrc: machine ИМЯ login ИМЯ password ЗНАЧЕНИЕ. Только с начала строки, и после значения — конец строки
# или следующее слово формата: иначе совпадала бы проза «default login and password are …»
_NETRC_WORDS = r"(?:machine|default|login|password|account|macdef)"
_NETRC = re.compile(rf"(?m)(?:^[ \t]*|(?<=[ \t]))(?:machine[ \t\r\n]+\S+|default)[ \t\r\n]+login[ \t\r\n]+\S+[ \t\r\n]+"
                    rf"password[ \t\r\n]+(?P<v>[^\s<$]\S*)(?=[ \t\r]*$|[ \t]+{_NETRC_WORDS}[ \t\r\n])")


_SPACES = re.compile(r"[ \t]*")
_NETRC_OPENING = re.compile(r"(?:machine|default)(?=\s)")


def _netrc_matches(text):
    # запись начинается с начала строки или идёт в строке, которая сама начинается с такой записи.
    # Начало строки ищется только в ещё не пройденном куске: иначе на длинной строке время растёт квадратично
    seen, first_word = 0, _SPACES.match(text).end()
    for m in _NETRC.finditer(text):
        newline = text.rfind("\n", seen, m.start())
        if newline >= 0:
            first_word = _SPACES.match(text, newline + 1).end()
        seen = m.start()
        starts_the_line = first_word >= m.start() or _NETRC_OPENING.match(text, first_word)
        if starts_the_line and not _is_placeholder_word(m.group("v")):
            yield Match("SECRET", *m.span("v"))


def _is_placeholder_word(value):
    return _PLACEHOLDER_WORD.fullmatch(value.rstrip(_AFTER_VALUE)) is not None


def _is_sensitive_name(name):
    return re.fullmatch(_SENSITIVE_KEY, name, re.I) is not None


def _is_default_literal(value):
    return value.lower() not in _NOT_A_VALUE and not _SUBSTRING.fullmatch(value)


def _is_flag_value(m):
    """Значение после «--password »: переменные, пути, названия аргументов и обычные слова отбрасываются."""
    if m.group("plain") is None:
        return _is_literal(m.group("key"), m.group("dq") or m.group("sq"), None, False)
    value = m.group("plain").rstrip(_AFTER_VALUE)
    if value.isalpha() or value.startswith(_NOT_AFTER_FLAG) or _ENV_NAME.fullmatch(value):
        return False  # «--password is required», --token TOKEN_FILE: в прозе и справке за флагом идёт слово
    return _is_literal(m.group("key"), None, value, False)


def _is_basic_credentials(token):
    try:
        return b":" in base64.b64decode(token + "=" * (-len(token) % 4), validate=True)
    except ValueError:
        return False  # слово вроде «authentication», а не base64 от «имя:пароль»


def _curl_matches(text):
    inside = False  # после слова curl и до конца команды
    for m in _CURL.finditer(text):
        if m.group("curl"):
            inside = True
        elif m.group("stop"):
            inside = False
        elif inside and not m.group("cont"):
            group = next(g for g in ("dq", "sq", "plain") if m.group(g) is not None)
            if not _is_placeholder_word(m.group(group)):
                yield Match("SECRET", *m.span(group))


def _special_matches(text, code):
    for m in _NAMED_DEFAULT.finditer(text):
        if _is_sensitive_name(m.group("name")) and _is_default_literal(m.group("v")):
            yield Match("SECRET", *m.span("v"))
    for m in _KEYED_DEFAULT.finditer(text):
        if _is_default_literal(m.group("v")):
            yield Match("SECRET", *m.span("v"))
    yield from _curl_matches(text)
    for m in _BASIC.finditer(text):
        if _is_basic_credentials(m.group("v")):
            yield Match("SECRET", *m.span("v"))
    if code:
        return  # в коде это разметка JSX и строки справки
    for m in _XML.finditer(text):
        raw = m.group("v")
        value = raw.strip()
        if value and _is_sensitive_name(m.group("tag")) and value.lower() not in _NOT_A_VALUE \
                and not _is_placeholder_word(value) and _is_literal(m.group("tag"), value, None, False):
            start = m.start("v") + len(raw) - len(raw.lstrip())
            yield Match("SECRET", start, start + len(value))
    yield from _netrc_matches(text)
    for m in _FLAG.finditer(text):
        if _is_flag_value(m):
            yield Match("SECRET", *m.span(next(g for g in ("dq", "sq", "plain") if m.group(g) is not None)))


_SECRET_PATTERNS = [
    # DSL-пара: "apiKey" "abc123"  -> только значение
    (re.compile(rf"(?i)[\"']{_SENSITIVE_KEY}[\"']\s+[\"'](?P<v>[^\"'<$][^\"']*)[\"']"), "v"),
    # известные форматы токенов
    (re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"), None),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), None),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}"), None),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}"), None),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]+"), None),  # JWT
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{20,}"), None),
    # URI с логином и паролем: scheme://user:pass@host
    (re.compile(r"(?i)\b[a-z][a-z0-9+.-]{1,15}://[^\s/@:\"'<>]+:[^\s/@\"'<>]+@[^\s\"'<>)]+"), None),
]

# ---- инфраструктура ----
_URL = re.compile(r"(?i)(?:\bjdbc:)?\b[a-z][a-z0-9+.-]{1,15}://[^\s\"'<>)\]]+")
_HOST = re.compile(r"(?i)(?<![\w.-])(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+(?:local|internal|corp|lan|intra)\b"
                   r"(?!\.(?:ya?ml|json|toml|md|txt|py|dsl|conf|cfg|ini|env|log|lock|sh|xml|html?|example)\b)")
# имя пакета в коде (org.gradle.internal.os.OperatingSystem) — не хост: корень пакета и три части и больше,
# либо продолжение до имени класса. Проверяется после совпадения, чтобы время оставалось линейным
_PACKAGE_ROOT = re.compile(r"(?:org|com|java|javax|jdk|sun|kotlin|android)\.[^.]+\.")
_CLASS_AHEAD = re.compile(r"(?:\.[a-z_]\w*)*\.[A-Z][a-z]")


def _is_package_name(text, m):
    return _PACKAGE_ROOT.match(m.group()) is not None or _CLASS_AHEAD.match(text, m.end()) is not None


_IP = re.compile(r"(?<![\d.])(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?!\.?\d)")

# ---- персональные данные ----
_EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-zА-Яа-я]{2,}")
_PHONE_RU = re.compile(r"(?<![\w+])(?:\+7|8)[\s(.-]*\d{3}[\s).-]*\d{3}[\s.-]*\d{2}[\s.-]*\d{2}(?!\d)")
_PHONE_INTL = re.compile(r"(?<![\w+])\+\d{1,3}[\s(.-]*\d{2,4}[\s).-]*\d{2,4}[\s.-]*\d{2,4}(?:[\s.-]*\d{2,4})?(?!\d)")


def _is_public_ip(text):
    """Локальные адреса не секрет, маскировать их незачем."""
    return not (text.startswith("127.") or text == "0.0.0.0")


def _candidates(text, code=False, dsl=False):
    lines = not code and not dsl
    yield from _key_value_matches(text, code, lines)
    if lines:
        yield from _block_matches(text)
    yield from _special_matches(text, code)
    yield from _private_key_matches(text)
    for pattern, group in _SECRET_PATTERNS:
        for m in pattern.finditer(text):
            s, e = m.span(group) if group else m.span()
            yield Match("SECRET", s, e)
    for m in _URL.finditer(text):
        yield Match("URL", *m.span())
    for m in _HOST.finditer(text):
        if not _is_package_name(text, m):
            yield Match("HOST", *m.span())
    for m in _IP.finditer(text):
        if _is_public_ip(m.group()):
            yield Match("IP", *m.span())
    for m in _EMAIL.finditer(text):
        yield Match("EMAIL", *m.span())
    for pattern in (_PHONE_RU, _PHONE_INTL):
        for m in pattern.finditer(text):
            yield Match("PHONE", *m.span())


# ---- DSL-режим (ADR 0006): слова из словаря только в строках и комментариях ----
# Порядок важен: строка или комментарий, начавшиеся раньше, «съедают» то, что внутри
# (например, // внутри строки — не комментарий). Незакрытая кавычка — строка до конца строки.
_DSL_REGIONS = re.compile(
    r'"""[\s\S]*?(?:"""|\Z)'            # текстовый блок """..."""
    r'|"(?:[^"\\\n]|\\.)*"?'              # строка "..." с экранированием
    r"|//[^\n]*"                          # // комментарий
    r"|/\*[\s\S]*?(?:\*/|\Z)"               # /* комментарий */
    r"|^[ \t]*#[^\n]*",                    # # комментарий — только в начале строки (иначе это цвет #1168bd)
    re.M,
)


def _inside_dsl_regions(text, matches):
    """Оставить только совпадения, целиком лежащие в строке или комментарии DSL."""
    regions = [m.span() for m in _DSL_REGIONS.finditer(text)]
    starts = [r[0] for r in regions]
    for match in matches:
        i = bisect.bisect_right(starts, match.start) - 1
        if i >= 0 and match.end <= regions[i][1]:
            yield match


def find(text, categories=ALL_CATEGORIES, terms=None, dsl=False, code=False):
    """Найти чувствительные фрагменты. Возвращает непересекающиеся Match по порядку в тексте.

    categories -- какие категории искать (по умолчанию все).
    terms      -- словарь названий и ФИО (Terms); без него NAME и PERSON не находятся.
    dsl        -- текст на Structurizr DSL: слова из словаря ищутся только в строках и
                  комментариях, чтобы не ломать идентификаторы кода (шаблонные детекторы — везде).
    code       -- файл с исходным кодом (is_code_file): секрет-литерал ищется только в кавычках.
    При пересечении побеждает тот, что начинается раньше; при равном начале — длиннее, затем по приоритету.
    """
    wanted = {kind for cat in categories for kind in CATEGORIES[cat]}
    candidates = list(_candidates(text, code, dsl))
    if terms is not None:
        term_matches = terms.matches(text)
        candidates.extend(_inside_dsl_regions(text, sorted(term_matches, key=lambda m: m.start)) if dsl else term_matches)
    found = [c for c in candidates if c.kind in wanted]
    found.sort(key=lambda m: (m.start, -(m.end - m.start), _PRIORITY[m.kind]))
    result, last_end = [], 0
    for m in found:
        if m.start >= last_end:
            result.append(m)
            last_end = m.end
    return result


# ---- словарь названий и ФИО ----

class MaskingError(Exception):
    """Маскирование не удалось. В сообщении никогда нет исходных значений (fail-closed)."""


MIN_TERM_LENGTH = 3  # короче — слишком много ложных замен
_TERM_KEYS = {"names": "NAME", "people": "PERSON"}


class Terms:
    """Словарь слов, которые нельзя найти шаблоном: названия систем/компаний и ФИО.

    Совпадение — целое слово, без учёта регистра, пробелы внутри термина = любые пробелы/переносы;
    при пересечении побеждает самое длинное. Склонения (Иванова вместо Иванов) не находятся —
    их нужно перечислить отдельными словами.
    """

    def __init__(self, names=(), people=()):
        self._count = {"NAME": len(set(names)), "PERSON": len(set(people))}
        self._patterns = []
        for kind, items in (("NAME", names), ("PERSON", people)):
            words = sorted(set(items), key=len, reverse=True)  # длинные первыми
            if words:
                alternatives = "|".join(r"\s+".join(re.escape(p) for p in w.split()) for w in words)
                self._patterns.append((kind, re.compile(rf"(?<!\w)(?:{alternatives})(?!\w)", re.I)))

    @property
    def is_empty(self):
        return not self._patterns

    def matches(self, text):
        for kind, pattern in self._patterns:
            for m in pattern.finditer(text):
                yield Match(kind, *m.span())

    def __repr__(self):  # только количество, без слов
        return f"Terms(names={self._count['NAME']}, people={self._count['PERSON']})"


def load_terms(path=None):
    """Прочитать словарь из masking.local.yaml. Нет файла — пустой словарь.

    Ошибки в файле останавливают работу (fail-closed): опечатка в ключе не должна
    тихо оставлять данные без защиты. В сообщениях нет самих слов из словаря.
    """
    path = Path(path) if path else Path.cwd() / "masking.local.yaml"  # словарь лежит вне git
    if not path.is_file():
        return Terms()
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        line = getattr(getattr(e, "problem_mark", None), "line", None)
        where = f", строка {line + 1}" if line is not None else ""
        raise MaskingError(f"Не удалось разобрать {path.name}{where}") from None
    if not isinstance(data, dict):
        raise MaskingError(f"{path.name}: ожидался словарь с ключами {', '.join(_TERM_KEYS)}")
    unknown = set(data) - set(_TERM_KEYS)
    if unknown:
        raise MaskingError(f"{path.name}: неизвестных ключей — {len(unknown)} (допустимо: {', '.join(_TERM_KEYS)})")
    lists = {}
    for key in _TERM_KEYS:
        items = data.get(key) or []
        if not isinstance(items, list):
            raise MaskingError(f"{path.name}: {key} должен быть списком")
        for i, item in enumerate(items, 1):
            if not isinstance(item, str) or len(item.strip()) < MIN_TERM_LENGTH:
                raise MaskingError(f"{path.name}: {key}[{i}] — нужна строка не короче {MIN_TERM_LENGTH} символов")
        lists[key] = [item.strip() for item in items]
    return Terms(names=lists["names"], people=lists["people"])


# ---- Masker: замена на заглушки и обратная подстановка ----


# <EMAIL_1>, а также мелкие искажения модели: <email_1>, < EMAIL 1 >, \<EMAIL_1\>
_PLACEHOLDER = re.compile(r"\\?<\s*([A-Za-z]+)[\s_-]*(\d+)\s*\\?>")


class Masker:
    """Заменяет чувствительные значения заглушками и возвращает их обратно.

    Таблица замен живёт только в памяти этого объекта: не пишется на диск, не попадает
    в repr и сообщения об ошибках. Один объект — один запуск агента: одно и то же
    значение всегда получает одну и ту же заглушку.

    Известный край: если в исходном тексте уже есть буквальная строка вроде "<EMAIL_1>",
    unmask подставит на её место значение из таблицы.
    """

    def __init__(self, categories=ALL_CATEGORIES, terms=None):
        self.categories = frozenset(categories)
        self.terms = terms
        self._by_value = {}        # (вид, значение) -> заглушка
        self._by_placeholder = {}  # (вид, номер) -> значение
        self._next = {}            # вид -> следующий номер

    def mask(self, text, dsl=False):
        """Текст с заглушками вместо чувствительных значений. dsl=True — для содержимого Structurizr DSL."""
        if not isinstance(text, str):
            raise MaskingError(f"ожидалась строка, получено {type(text).__name__}")
        try:
            out, pos = [], 0
            for m in find(text, self.categories, self.terms, dsl):
                out.append(text[pos:m.start])
                out.append(self._placeholder(m.kind, text[m.start:m.end]))
                pos = m.end
            out.append(text[pos:])
            return "".join(out)
        except MaskingError:
            raise
        except Exception:
            # исходное исключение может содержать значение — наружу его не отдаём
            raise MaskingError("не удалось замаскировать текст; отправка отменена") from None

    def unmask(self, text):
        """Вернуть исходные значения вместо заглушек. Неизвестные заглушки остаются как есть."""
        def restore(m):
            key = (m.group(1).upper(), int(m.group(2)))
            return self._by_placeholder.get(key, m.group(0))
        return _PLACEHOLDER.sub(restore, text)  # один проход: подставленное повторно не сканируется

    def replacements(self):
        """[(заглушка, вид, значение)] в порядке появления — для предпросмотра.

        Значения секретов не отдаются никогда (None): даже этот метод не может их раскрыть.
        """
        return [(f"<{kind}_{number}>", kind, None if kind == "SECRET" else value)
                for (kind, number), value in self._by_placeholder.items()]

    def counts(self):
        """Сколько разных значений замаскировано по видам, например {"EMAIL": 2}."""
        return dict(self._next_counts())

    def _next_counts(self):
        return {kind: n - 1 for kind, n in self._next.items()}

    def _placeholder(self, kind, value):
        key = (kind, value)
        if key not in self._by_value:
            number = self._next.get(kind, 1)
            self._next[kind] = number + 1
            self._by_value[key] = f"<{kind}_{number}>"
            self._by_placeholder[(kind, number)] = value
        return self._by_value[key]

    def __repr__(self):  # без значений
        return f"Masker(categories={sorted(self.categories)}, counts={self.counts()})"


def build_masker(categories, terms_file, notify=None):
    """Собрать Masker из настроек конфига и предупредить о слабой защите.

    Ошибка в файле словаря (MaskingError) пробрасывается: агент не должен стартовать
    с неработающей защитой. notify(text) получает предупреждения (в них нет значений).
    """
    notify = notify or (lambda text: None)
    categories = frozenset(categories)
    terms = load_terms(terms_file)
    if not categories:
        notify("⚠️ Маскирование отключено (masking.categories пуст): данные уйдут наружу как есть")
    elif "names" in categories and terms.is_empty:
        notify(f"⚠️ Словарь названий пуст или не найден ({Path(terms_file).name}): "
               "названия систем, компаний и ФИО маскироваться не будут")
    return Masker(categories=categories, terms=terms)
