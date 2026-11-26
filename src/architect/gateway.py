"""Маскирование чувствительных данных (spec 002, ADR 0005).

find() возвращает позиции чувствительных фрагментов; Masker заменяет их заглушками
(<EMAIL_1>) и возвращает исходные значения обратно (mask / unmask).

Это best-effort: шаблоны находят типовые форматы, но не дают гарантии.
Названия систем и ФИО шаблонами не найти — для них будет словарь (задача 3).
"""
import re
from dataclasses import dataclass

# категории из architect.yaml -> какие виды данных в них входят
CATEGORIES = {
    "secrets": ("SECRET",),
    "personal": ("EMAIL", "PHONE"),
    "infrastructure": ("URL", "HOST", "IP"),
}
ALL_CATEGORIES = frozenset(CATEGORIES)
_KIND_CATEGORY = {kind: cat for cat, kinds in CATEGORIES.items() for kind in kinds}

# при совпадении диапазонов побеждает вид с меньшим номером
_PRIORITY = {"SECRET": 0, "URL": 1, "EMAIL": 2, "HOST": 3, "IP": 4, "PHONE": 5}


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
_SENSITIVE_KEY = (r"[\w.-]*(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key"
                  r"|private[_-]?key|credentials?)")
# значение не должно быть уже заглушкой (<...>) или переменной (${...}) — так маскирование идемпотентно
_VALUE = r"[^\s\"',;}\]<$][^\s\"',;}\]]*"

_SECRET_PATTERNS = [
    # key=value, key: value, "key": "value"  -> маскируем только значение
    (re.compile(rf"(?i)(?<![\w.-]){_SENSITIVE_KEY}[\"']?\s*[:=]\s*[\"']?(?P<v>{_VALUE})"), "v"),
    # DSL-пара: "apiKey" "abc123"  -> только значение
    (re.compile(rf"(?i)[\"']{_SENSITIVE_KEY}[\"']\s+[\"'](?P<v>[^\"'<$][^\"']*)[\"']"), "v"),
    # известные форматы токенов
    (re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"), None),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), None),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}"), None),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}"), None),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]+"), None),  # JWT
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{20,}"), None),
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S), None),
    # URI с логином и паролем: scheme://user:pass@host
    (re.compile(r"(?i)\b[a-z][a-z0-9+.-]{1,15}://[^\s/@:\"'<>]+:[^\s/@\"'<>]+@[^\s\"'<>)]+"), None),
]

# ---- инфраструктура ----
_URL = re.compile(r"(?i)(?:\bjdbc:)?\b[a-z][a-z0-9+.-]{1,15}://[^\s\"'<>)\]]+")
_HOST = re.compile(r"(?i)(?<![\w.-])(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+(?:local|internal|corp|lan|intra)\b")
_IP = re.compile(r"(?<![\d.])(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?!\.?\d)")

# ---- персональные данные ----
_EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-zА-Яа-я]{2,}")
_PHONE_RU = re.compile(r"(?<![\w+])(?:\+7|8)[\s(.-]*\d{3}[\s).-]*\d{3}[\s.-]*\d{2}[\s.-]*\d{2}(?!\d)")
_PHONE_INTL = re.compile(r"(?<![\w+])\+\d{1,3}[\s(.-]*\d{2,4}[\s).-]*\d{2,4}[\s.-]*\d{2,4}(?:[\s.-]*\d{2,4})?(?!\d)")


def _is_public_ip(text):
    """Локальные адреса не секрет, маскировать их незачем."""
    return not (text.startswith("127.") or text == "0.0.0.0")


def _candidates(text):
    for pattern, group in _SECRET_PATTERNS:
        for m in pattern.finditer(text):
            s, e = m.span(group) if group else m.span()
            yield Match("SECRET", s, e)
    for m in _URL.finditer(text):
        yield Match("URL", *m.span())
    for m in _HOST.finditer(text):
        yield Match("HOST", *m.span())
    for m in _IP.finditer(text):
        if _is_public_ip(m.group()):
            yield Match("IP", *m.span())
    for m in _EMAIL.finditer(text):
        yield Match("EMAIL", *m.span())
    for pattern in (_PHONE_RU, _PHONE_INTL):
        for m in pattern.finditer(text):
            yield Match("PHONE", *m.span())


def find(text, categories=ALL_CATEGORIES):
    """Найти чувствительные фрагменты. Возвращает непересекающиеся Match по порядку в тексте.

    categories -- какие категории искать (по умолчанию все).
    При пересечении побеждает тот, что начинается раньше; при равном начале — длиннее, затем по приоритету.
    """
    wanted = {kind for cat in categories for kind in CATEGORIES[cat]}
    found = [c for c in _candidates(text) if c.kind in wanted]
    found.sort(key=lambda m: (m.start, -(m.end - m.start), _PRIORITY[m.kind]))
    result, last_end = [], 0
    for m in found:
        if m.start >= last_end:
            result.append(m)
            last_end = m.end
    return result


# ---- Masker: замена на заглушки и обратная подстановка ----

class MaskingError(Exception):
    """Маскирование не удалось. В сообщении никогда нет исходных значений (fail-closed)."""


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

    def __init__(self, categories=ALL_CATEGORIES):
        self.categories = frozenset(categories)
        self._by_value = {}        # (вид, значение) -> заглушка
        self._by_placeholder = {}  # (вид, номер) -> значение
        self._next = {}            # вид -> следующий номер

    def mask(self, text):
        """Текст с заглушками вместо чувствительных значений."""
        if not isinstance(text, str):
            raise MaskingError(f"ожидалась строка, получено {type(text).__name__}")
        try:
            out, pos = [], 0
            for m in find(text, self.categories):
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
