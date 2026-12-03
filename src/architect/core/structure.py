"""Структура IaC и конфигов без значений настроек (spec 007, ADR 0019).

Принцип: не искать секреты, а строить выдачу с нуля только из разрешённых полей. Всё остальное не выводится.
То, что всё же выводится (имена, образы, пути, порты), дополнительно проходит маскирование.
"""
import re
from pathlib import Path

import yaml

from architect.core.gateway import ALL_CATEGORIES, Masker
from architect.core.tools import Tool, ToolError, ToolResult

MAX_INPUT_CHARS = 500_000
MAX_VALUE_CHARS = 200

_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")          # сервис, сеть, том, переменная, ключ
_IMAGE = re.compile(r"[\w./:@${}<>-]+")
_PORT_PART = r"(?:\d+(?:-\d+)?|\$\{\w+\}|\$\w+)"
_PORT = re.compile(rf"(?:(?:\d{{1,3}}(?:\.\d{{1,3}}){{3}}|\[[0-9a-fA-F:]+\]):)?(?:{_PORT_PART}?:)?{_PORT_PART}(?:/(?:tcp|udp|sctp))?")

# схемы подключения, которые можно назвать: выводится только слово из этого списка
_SCHEMES = ("jdbc:postgresql", "jdbc:mysql", "jdbc:mariadb", "jdbc:oracle", "jdbc:sqlserver", "jdbc:h2", "jdbc:sqlite",
            "jdbc:clickhouse", "r2dbc:postgresql", "postgresql", "postgres", "mysql", "mongodb+srv", "mongodb", "redis",
            "rediss", "amqp", "amqps", "kafka", "nats", "http", "https", "grpc", "ws", "wss", "ldap", "ldaps", "smtp", "s3")
_ADDRESS_KEY = re.compile(r"(?i)host|url|uri|addr|server|endpoint|broker")

_SERVICE_FIELDS = ("image", "build", "ports", "expose", "depends_on", "networks", "profiles", "environment",
                   "env_file", "volumes", "secrets", "configs")
_TOP_NAMES = ("networks", "volumes", "secrets", "configs")


class StructureError(Exception):
    """Структуру получить нельзя. В сообщении никогда нет фрагментов файла."""


class _Loader(yaml.SafeLoader):
    """Все значения — строки: иначе порт 22:22 станет числом, а ошибка в дате — исключением с содержимым."""


_Loader.yaml_implicit_resolvers = {
    first: [(tag, pattern) for tag, pattern in resolvers if tag in ("tag:yaml.org,2002:merge", "tag:yaml.org,2002:null")]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


# ---- очистка того, что выводится ----

def _split_interpolations(value):
    """(строка, где ${VAR:-значение} заменено на ${VAR}; строка, где вместо ${...} подставлено значение по умолчанию).

    Несбалансированные скобки — (None, None): такую строку не выводим и не разбираем.
    """
    shown, resolved, i = [], [], 0
    while i < len(value):
        if not value.startswith("${", i):
            shown.append(value[i])
            resolved.append(value[i])
            i += 1
            continue
        depth, j = 1, i + 2
        while j < len(value) and depth:
            if value.startswith("${", j):
                depth, j = depth + 1, j + 2
                continue
            depth -= value[j] == "}"
            j += 1
        if depth:
            return None, None
        inner = value[i + 2:j - 1]
        name = re.match(r"\w*", inner).group()
        if not name:
            return None, None
        shown.append("${" + name + "}")
        default = re.match(r":?-(.*)", inner[len(name):], re.S)
        if default:
            nested = _split_interpolations(default.group(1))[1]
            if nested is None:
                return None, None
            resolved.append(nested)
        i = j
    return "".join(shown), "".join(resolved)


class _Output:
    """Единственная дверь в выдачу: любая строка из файла проходит через clean()."""

    def __init__(self, categories, terms):
        # свой маскировщик: unmask для него не вызывается, метки не раскрываются другими инструментами
        self.masker = Masker(categories=frozenset(categories) | {"secrets"}, terms=terms)

    def clean(self, value, pattern=None):
        """Строка для выдачи или None, если выводить её нельзя."""
        if not isinstance(value, str) or not value or len(value) > MAX_VALUE_CHARS or "\n" in value:
            return None
        value, _ = _split_interpolations(value)
        if value is None:
            return None
        value = re.sub(r"://[^/\s]*@", "://<hidden>@", value)   # логин или токен в адресе
        if "://" in value:
            value = value.split("?", 1)[0]                      # параметры адреса
        elif "@" in value and not re.search(r"@sha256:[0-9a-f]{64}$", value):
            value = "<hidden>@" + value.rsplit("@", 1)[1]
        if pattern is not None and not pattern.fullmatch(value):
            return None
        return self.masker.mask(value)

    def names(self, values, pattern=_NAME):
        cleaned = (self.clean(v, pattern) for v in values)
        return list(dict.fromkeys(c for c in cleaned if c is not None))


# ---- docker compose ----

def _items(value):
    """Список, ключи словаря или одиночная строка — как список."""
    if isinstance(value, dict):
        return list(value)
    if isinstance(value, list):
        return value
    return [value] if isinstance(value, str) else []


def _environment(value):
    """[(имя, значение или None)]. Значения дальше подсказок о связях не уходят."""
    if isinstance(value, dict):
        return [(k, v) for k, v in value.items()]
    pairs = []
    for item in value if isinstance(value, list) else []:
        if isinstance(item, str):
            name, sep, rest = item.partition("=")
            pairs.append((name, rest if sep else None))
    return pairs


def _hints(pairs, others):
    refers, schemes = [], []
    for name, value in pairs:
        if not isinstance(value, str):
            continue
        resolved = _split_interpolations(value.strip())[1]
        if resolved is None:
            continue
        scheme = _scheme(resolved)
        if scheme:
            schemes.append(scheme)
        for service in others:
            escaped = re.escape(service)
            in_address = re.search(rf"(?://|@){escaped}(?=$|[:/,?])|^{escaped}:\d", resolved)
            if in_address or (resolved == service and isinstance(name, str) and _ADDRESS_KEY.search(name)):
                refers.append(service)
    return list(dict.fromkeys(refers)), list(dict.fromkeys(schemes))


def _scheme(resolved):
    """Известная схема подключения в начале значения: наружу выходит только слово из списка _SCHEMES."""
    for scheme in _SCHEMES:
        ends = ("://", ":") if scheme.startswith(("jdbc:", "r2dbc:")) else ("://",)
        if resolved.startswith(tuple(scheme + end for end in ends)):
            return scheme
    return None


def _port(value, out):
    if isinstance(value, dict):  # длинная запись
        target, published = value.get("target"), value.get("published")
        if not isinstance(target, str):
            return None
        value = f"{published}:{target}" if isinstance(published, str) else target
    return out.clean(value, _PORT)


def _build(value, out):
    if isinstance(value, str):
        return out.clean(value)
    if isinstance(value, dict):
        picked = {key: out.clean(value.get(key)) for key in ("context", "dockerfile")}
        return {k: v for k, v in picked.items() if v is not None} or None
    return None


def _service(name, body, all_services, declared_volumes, out):
    result = {}
    image = out.clean(body.get("image"), _IMAGE)
    if image:
        result["image"] = image
    build = _build(body.get("build"), out)
    if build:
        result["build"] = build
    for field in ("ports", "expose"):
        ports = [p for p in (_port(v, out) for v in _items(body.get(field))) if p]
        if ports:
            result[field] = ports
    pairs = _environment(body.get("environment"))
    env_file = body.get("env_file")
    env_files = [v.get("path") if isinstance(v, dict) else v
                 for v in ([env_file] if isinstance(env_file, dict) else _items(env_file))]
    volumes = [v.get("source") if isinstance(v, dict) else v.split(":", 1)[0]
               for v in _items(body.get("volumes")) if isinstance(v, (str, dict))]
    refs = {field: [v.get("source") if isinstance(v, dict) else v for v in _items(body.get(field))]
            for field in ("secrets", "configs")}
    lists = {
        "depends_on": out.names(_items(body.get("depends_on"))),
        "networks": out.names(_items(body.get("networks"))),
        "profiles": out.names(_items(body.get("profiles"))),
        "environment": out.names(n for n, _ in pairs),
        "env_file": [p for p in (out.clean(f) for f in env_files) if p],
        "volumes": out.names(v for v in volumes if isinstance(v, str) and v in declared_volumes),   # только именованные тома, без путей хоста
        "secrets": out.names(refs["secrets"]),
        "configs": out.names(refs["configs"]),
    }
    refers, schemes = _hints(pairs, [s for s in all_services if s != name])
    lists["refers_to"], lists["schemes"] = out.names(refers), schemes
    result.update({k: v for k, v in lists.items() if v})
    empty = out.names(n for n, v in pairs if v == "" and isinstance(n, str) and not _SECRET_KEY.search(n))
    if empty:
        result["empty"] = empty
    return result


def compose_structure(text: str, categories=ALL_CATEGORIES, terms=None) -> str:
    """Структура docker-compose файла в виде YAML. Секреты маскируются всегда, остальное — по categories."""
    if len(text) > MAX_INPUT_CHARS:
        raise StructureError("файл слишком большой для разбора")
    try:
        data = yaml.load(text, Loader=_Loader)
    except Exception:  # в тексте исключения YAML есть куски файла: наружу его не отдаём
        raise StructureError("не удалось разобрать YAML") from None
    if not isinstance(data, dict) or not isinstance(data.get("services"), dict):
        raise StructureError("это не docker compose: нет раздела services")

    try:
        return _describe(data, _Output(categories, terms))
    except Exception:  # неожиданная форма файла или сбой маскирования: ничего не выдаём (fail-closed)
        raise StructureError("не удалось построить структуру файла") from None


def _describe(data, out) -> str:
    services = {k: v for k, v in data["services"].items() if isinstance(k, str) and _NAME.fullmatch(k)}
    declared_volumes = {v for v in _items(data.get("volumes")) if isinstance(v, str)}
    result, omitted = {"services": {}}, [k for k in data if k not in ("services", *_TOP_NAMES)]
    for name, body in services.items():
        body = body if isinstance(body, dict) else {}
        result["services"][out.clean(name)] = _service(name, body, list(services), declared_volumes, out)
        omitted += [k for k in body if k not in _SERVICE_FIELDS]
    for field in _TOP_NAMES:
        names = out.names(_items(data.get(field)))
        if names:
            result[field] = names
    omitted = out.names(omitted)
    if omitted:
        result["omitted"] = sorted(omitted)
    return yaml.safe_dump(result, allow_unicode=True, sort_keys=False)


# ---- Dockerfile ----

_INSTRUCTIONS = frozenset("FROM RUN CMD LABEL MAINTAINER EXPOSE ENV ADD COPY ENTRYPOINT VOLUME USER WORKDIR ARG ONBUILD "
                          "STOPSIGNAL HEALTHCHECK SHELL".split())
_HEREDOC_CAPABLE = ("RUN", "COPY", "ADD", "ONBUILD")
_HEREDOC = re.compile(r"""\d*<<(-?)(["']?)([A-Za-z_][\w.-]*)\2""")
_BACKTICK = chr(96)


def _escape_char(lines):
    """Директива `# escape=` действует только в самом начале файла."""
    for line in lines:
        directive = re.match(r"#\s*(\w+)\s*=\s*(\S+)\s*$", line.strip())
        if not directive:
            break
        if directive.group(1).lower() == "escape":
            if directive.group(2) not in ("\\", _BACKTICK):
                raise StructureError("неизвестный символ escape в Dockerfile")
            return directive.group(2)
    return "\\"


def _instructions(lines, escape):
    """(ИНСТРУКЦИЯ, аргументы): продолжения строк склеены, комментарии и тела heredoc пропущены."""
    i, buffer = 0, ""
    while i < len(lines):
        line = lines[i].rstrip()
        i += 1
        if not line.strip() or line.lstrip().startswith("#"):
            continue  # внутри продолжения строки Docker их тоже выбрасывает
        if line.endswith(escape):
            buffer += line[:-1]
            if i < len(lines):
                continue
            line = ""
        parts = (buffer + line).strip().split(None, 1)
        buffer = ""
        if not parts:
            continue
        name, rest = parts[0].upper(), parts[1] if len(parts) > 1 else ""
        if name not in _INSTRUCTIONS:
            raise StructureError("Dockerfile разобрать не удалось: неизвестная инструкция")
        if name in _HEREDOC_CAPABLE:
            i = _skip_heredocs(lines, i, rest)
        yield name, rest


def _skip_heredocs(lines, i, rest):
    """Номер строки после тел всех heredoc этой инструкции: в них может лежать что угодно."""
    for word in rest.split():
        if not re.match(r"\d*<<(?!<)", word):
            continue
        marker = _HEREDOC.fullmatch(word)
        if not marker:
            raise StructureError("Dockerfile разобрать не удалось: непонятный heredoc")
        strip_tabs, end = marker.group(1), marker.group(3)
        while i < len(lines) and (lines[i].lstrip("\t") if strip_tabs else lines[i]) != end:
            i += 1
        if i >= len(lines):
            raise StructureError("Dockerfile разобрать не удалось: heredoc без конца")
        i += 1
    return i


def _words(text, escape):
    """Слова с учётом кавычек и экранирования: имя нельзя выхватить из середины значения."""
    words, current, quote, i = [], "", "", 0
    while i < len(text):
        char = text[i]
        if char == escape and quote != "'" and i + 1 < len(text):
            current += text[i:i + 2]
            i += 2
            continue
        if quote:
            quote = "" if char == quote else quote
            current += char
        elif char in "\"'":
            quote = char
            current += char
        elif char.isspace():
            if current:
                words.append(current)
            current = ""
        else:
            current += char
        i += 1
    if quote:
        raise StructureError("Dockerfile разобрать не удалось: незакрытая кавычка")
    return words + [current] if current else words


def _env_names(rest, escape):
    first = rest.split(None, 1)[0] if rest else ""
    if "=" not in first:
        return [first]  # старая запись `ENV ИМЯ значение`: всё после имени — значение
    words = _words(rest, escape)
    if any("=" not in word for word in words):
        raise StructureError("Dockerfile разобрать не удалось: непонятная запись ENV")
    return [word.partition("=")[0] for word in words]


def _dockerfile(text, out) -> str:
    lines = [line.rstrip("\r") for line in text.lstrip("\ufeff").split("\n")]
    escape = _escape_char(lines)
    global_args, stages, omitted = [], [], []
    for name, rest in _instructions(lines, escape):
        if name == "FROM":
            words = [w for w in rest.split() if not w.startswith("--")]
            stage = {"from": out.clean(words[0], _IMAGE) if words else None}
            if len(words) == 3 and words[1].upper() == "AS":
                stage["name"] = out.clean(words[2], _NAME)
            stages.append({k: v for k, v in stage.items() if v})
            continue
        if name == "ARG":
            key, found = "arg", out.names(word.partition("=")[0] for word in _words(rest, escape))
        elif name == "ENV":
            key, found = "env", out.names(_env_names(rest, escape))
        elif name == "EXPOSE":
            key, found = "expose", out.names(rest.split(), _PORT)
        else:
            omitted.append(name)
            continue
        if not found:
            continue
        if stages:
            stages[-1][key] = list(dict.fromkeys(stages[-1].get(key, []) + found))
        elif name == "ARG":
            global_args += found
    if not stages:
        raise StructureError("это не Dockerfile: нет инструкции FROM")
    result = {}
    if global_args:
        result["global_args"] = list(dict.fromkeys(global_args))
    result["stages"] = stages
    if omitted:
        result["omitted"] = sorted(set(omitted))
    return yaml.safe_dump(result, allow_unicode=True, sort_keys=False)


def dockerfile_structure(text: str, categories=ALL_CATEGORIES, terms=None) -> str:
    """Структура Dockerfile: базовые образы, порты, имена ENV и ARG. Значения и команды не выводятся."""
    if len(text) > MAX_INPUT_CHARS:
        raise StructureError("файл слишком большой для разбора")
    try:
        return _dockerfile(text, _Output(categories, terms))
    except StructureError:
        raise
    except Exception:  # fail-closed: сообщение исключения может содержать кусок файла
        raise StructureError("не удалось построить структуру файла") from None


# ---- конфиги приложения и .env: только названия ключей ----

MAX_NODES = 20_000  # защита от «бомбы» из якорей YAML и гигантских конфигов
_KEY = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.\-\[\]]*")
# что лежит под таким ключом, не раскрываем: `password: {abc}` для YAML — словарь с ключом abc
_SECRET_KEY = re.compile(r"(?i)pass|pwd|secret|token|credential|api[_-]?key|private[_-]?key|access[_-]?key"
                         r"|signing[_-]?key|encryption[_-]?key")
_QUOTES = ('"', "'", _BACKTICK)


def _looks_random(key):
    return len(key) >= 24 and not re.search(r"[_.\-]", key) and all(re.search(p, key) for p in ("[a-z]", "[A-Z]", "[0-9]"))


class _Keys:
    """Собранные названия ключей, подсказки о схемах и счётчик пропущенного."""

    def __init__(self, out):
        self.out, self.keys, self.schemes, self.skipped = out, {}, {}, 0
        self.empty, self.filled = {}, set()

    def clean(self, key):
        cleaned = self.out.clean(key, _KEY) if isinstance(key, str) and not _looks_random(key) else None
        if cleaned is None:
            self.skipped += 1
        return cleaned

    def add(self, path, value):
        self.keys[path] = None
        if value in (None, "", [], {}) and not _SECRET_KEY.search(path):
            self.empty[path] = None
        else:
            self.filled.add(path)
        if isinstance(value, str):
            # у Spring значение по умолчанию пишется как ${ИМЯ:значение}
            resolved = _split_interpolations(re.sub(r"^(?:\$\{[\w.\-]+:-?)+", "", value.strip()))[1]
            scheme = _scheme(resolved) if resolved else None
            if scheme:
                self.schemes[path] = scheme

    def result(self):
        result = {"keys": list(self.keys)}
        if self.schemes:
            result["schemes"] = self.schemes
        empty = [path for path in self.empty if path not in self.filled]  # в списках ключ повторяется
        if empty:
            result["empty"] = empty
        if self.skipped:
            result["skipped"] = self.skipped
        return result


def _walk(node, prefix, found, budget):
    budget[0] -= 1
    if budget[0] < 0:
        raise StructureError("конфиг слишком большой для разбора")
    if isinstance(node, list):
        for item in node:  # из списков берём только ключи вложенных словарей, сами элементы — значения
            _walk(item, prefix, found, budget)
        return
    if not isinstance(node, dict):
        return
    for key, value in node.items():
        name = found.clean(key)
        if name is None:
            continue
        path = f"{prefix}.{name}" if prefix else name
        nested = isinstance(value, dict) or (isinstance(value, list) and any(isinstance(v, (dict, list)) for v in value))
        if nested and value and not _SECRET_KEY.search(key):
            _walk(value, path, found, budget)
        else:
            found.add(path, value)


def _guarded(text, categories, terms, build) -> str:
    """Общие предохранители конфигов; любая неожиданность — отказ без содержимого."""
    if len(text) > MAX_INPUT_CHARS:
        raise StructureError("файл слишком большой для разбора")
    if "PRIVATE KEY-----" in text:
        raise StructureError("в файле есть приватный ключ: структура не выдаётся")
    try:
        result = build(text.removeprefix(chr(0xFEFF)), _Output(categories, terms))
        return yaml.safe_dump(result, allow_unicode=True, sort_keys=False)
    except StructureError:
        raise
    except Exception:
        raise StructureError("не удалось построить структуру файла") from None


def _config_yaml(text, out):
    documents, budget = [], [MAX_NODES]
    for document in yaml.load_all(text, Loader=_Loader):
        if document is None:
            continue
        if not isinstance(document, dict):
            raise StructureError("это не конфиг: ожидались пары «ключ: значение»")
        found = _Keys(out)
        _walk(document, "", found, budget)
        documents.append(found.result())
    return {"documents": documents}


def _properties(text, out):
    found, buffer = _Keys(out), None
    for raw in re.split(r"\r\n|\r|\n", text) + [""]:
        line = raw.lstrip()
        if buffer is None and (not line or line.startswith(("#", "!"))):
            continue
        if (len(line.rstrip()) - len(line.rstrip().rstrip("\\"))) % 2:
            if line != line.rstrip():
                raise StructureError("пробел после обратной косой черты обрывает продолжение строки: структура не выдаётся")
            buffer = (buffer or "") + line[:-1]
            continue
        logical, buffer = (buffer or "") + line, None
        pair = re.match(r"((?:\\.|[^\s=:\\])+)\s*[=:](.*)$", logical)
        if not pair:
            found.skipped += bool(logical)
            continue
        key = found.clean(pair.group(1))
        if key:
            found.add(key, pair.group(2).strip().replace("\\:", ":"))
    return found.result()


def _closing_quote(text, quote):
    i = 0
    while i < len(text):
        if text[i] == "\\" and quote == '"':
            i += 2
            continue
        if text[i] == quote:
            return i
        i += 1
    return -1


def _env(text, out):
    found, lines, i = _Keys(out), text.split("\n"), 0
    while i < len(lines):
        line = lines[i].strip()
        i += 1
        if not line or line.startswith("#"):
            continue
        pair = re.match(r"(?:export\s+)?([A-Za-z_][\w.\-]*)\s*=(.*)$", line)
        if not pair:
            raise StructureError("непонятная строка в .env: структура не выдаётся")
        value = pair.group(2).strip()
        if value.startswith(_QUOTES):
            quote, body = value[0], value[1:]
            while _closing_quote(body, quote) < 0:
                if i >= len(lines):
                    raise StructureError("незакрытая кавычка в .env: структура не выдаётся")
                body += "\n" + lines[i].rstrip("\r")
                i += 1
            end = _closing_quote(body, quote)
            tail = body[end + 1:].strip()
            if tail and not tail.startswith("#"):
                raise StructureError("непонятная строка в .env: структура не выдаётся")
            value = body[:end]
        else:
            continued = value
            while continued.endswith("\\") and i < len(lines):  # продолжение для shell: это всё ещё значение
                continued = lines[i].rstrip()
                i += 1
        key = found.clean(pair.group(1))
        if key:
            found.add(key, value)
    return found.result()


def config_yaml_structure(text: str, categories=ALL_CATEGORIES, terms=None) -> str:
    """Названия ключей YAML-конфига приложения (по документам) и известные схемы подключений."""
    return _guarded(text, categories, terms, _config_yaml)


def properties_structure(text: str, categories=ALL_CATEGORIES, terms=None) -> str:
    """Названия ключей .properties; строки без = или : пропускаются."""
    return _guarded(text, categories, terms, _properties)


def env_structure(text: str, categories=ALL_CATEGORIES, terms=None) -> str:
    """Имена переменных .env; всё непонятное — отказ."""
    return _guarded(text, categories, terms, _env)


# ---- инструмент read_structure ----

MAX_FILE_BYTES = 2_000_000
DEFAULT_OUTPUT_CHARS = 60_000
HEADER = "# Структура файла: значения настроек не выводятся. Маскирование — best-effort, не гарантия.\n"

# вид файла определяется по имени; всё, чего здесь нет, не разбирается
_KINDS = (
    (re.compile(r"(?i)(?:docker-compose|compose)(?:[.\-][\w.\-]+)?\.ya?ml"), compose_structure),
    (re.compile(r"(?i)dockerfile(?:[.\-][\w.\-]+)?|[\w.\-]+\.dockerfile"), dockerfile_structure),
    (re.compile(r"(?i)application(?:[.\-][\w.\-]+)?\.ya?ml"), config_yaml_structure),
    (re.compile(r"(?i)application(?:[.\-][\w.\-]+)?\.properties"), properties_structure),
    (re.compile(r"(?i)\.env(?:\.[\w.\-]+)?|[\w.\-]+\.env"), env_structure),
)
SUPPORTED = "docker-compose*.yml, compose*.yml, Dockerfile*, application*.yml/.yaml/.properties, .env*"


def parser_for(name: str):
    """Разборщик по имени файла или None."""
    return next((parse for pattern, parse in _KINDS if pattern.fullmatch(name)), None)


def file_structure(project, path: str, categories=ALL_CATEGORIES, terms=None) -> str:
    """Структура файла проекта. Только внутри проекта; в ошибках нет содержимого."""
    root = Path(project).resolve()
    target = (root / path).resolve()  # раскрывает '..' и симлинки: вид файла определяем по настоящему имени
    if not target.is_relative_to(root):
        raise StructureError(f"путь {path!r} вне директории проекта")
    if not target.is_file():
        raise StructureError(f"файл {path!r} не найден")
    parse = parser_for(target.name)
    if parse is None:
        raise StructureError(f"этот вид файла не поддерживается (есть: {SUPPORTED})")
    try:
        if target.stat().st_size > MAX_FILE_BYTES:
            raise StructureError("файл слишком большой для разбора")
        data = target.read_bytes()
    except OSError:
        raise StructureError("не удалось прочитать файл") from None
    if b"\0" in data:
        raise StructureError("это бинарный файл")
    return HEADER + parse(data.decode("utf-8", errors="replace"), categories=categories, terms=terms)


def make_read_structure(max_chars=DEFAULT_OUTPUT_CHARS) -> Tool:
    def run(project, args, masker):
        # настройки берём из маскировщика сервера, но метки у структуры свои: другой инструмент их не раскроет
        options = {} if masker is None else {"categories": masker.categories, "terms": masker.terms}
        try:
            text = file_structure(project, args.get("path", ""), **options)
        except StructureError as e:
            raise ToolError(str(e)) from None
        if len(text) > max_chars:
            text = text[:max_chars] + "\n# ... выдача обрезана"
        return ToolResult(text)

    return Tool(
        spec={
            "type": "function",
            "function": {
                "name": "read_structure",
                "description": "Структура файла инфраструктуры или конфигурации БЕЗ значений настроек: сервисы, образы, "
                               "порты, зависимости, имена переменных и ключей. Поддерживаются " + SUPPORTED + ". "
                               "Используй вместо обычного чтения для этих файлов, особенно если scan нашёл в них секреты. "
                               "Ничего не отправляет наружу. Если инструмент отказал, не читай такой файл с секретами другим "
                               "способом.",
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string", "description": "файл внутри проекта, например docker-compose.yml"}},
                    "required": ["path"],
                },
            },
        },
        run=run,
    )
