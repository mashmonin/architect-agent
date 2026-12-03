"""Структура Dockerfile без значений (spec 007, задача 2). «Секреты» — вымышленные метки-канарейки."""
import pytest
import yaml

from architect.core.structure import MAX_INPUT_CHARS, StructureError, dockerfile_structure

CANARY = "Zq9Canary"

LEAKY = f"""# syntax=docker/dockerfile:1
# комментарий {CANARY}01
ARG BASE_TAG={CANARY}02
ARG REGISTRY
FROM --platform=linux/amd64 eclipse-temurin:${{BASE_TAG:-{CANARY}03}} AS build
RUN curl -H "token: {CANARY}04" https://example.org \\
    # комментарий внутри продолжения {CANARY}05
    && echo {CANARY}06 \\

    ENV {CANARY}07=это_всё_ещё_RUN
RUN <<EOF
ENV {CANARY}08=1
FROM {CANARY}09
EOF
COPY <<-"CONF" /etc/app.conf
\tENV {CANARY}10=1
\tCONF
ENV SMTP_AUTH={CANARY}11 GREETING="hello {CANARY}12=x" ESCAPED=a\\ {CANARY}13=y
ENV LEGACY_NAME {CANARY}14 {CANARY}15=z
ENV MULTI="{CANARY}16 \\
{CANARY}17=q"
LABEL note={CANARY}18
EXPOSE 8080 9090/udp ${{PORT:-{CANARY}19}}

from nginx:1.27
arg TOKEN="{CANARY}20" MODE
copy --from=build /app /usr/share/nginx/html
CMD ["run", "{CANARY}21"]
HEALTHCHECK CMD curl {CANARY}22
"""


def parsed(text, **kwargs):
    return yaml.safe_load(dockerfile_structure(text, **kwargs))


def test_no_disallowed_value_reaches_the_output():
    out = dockerfile_structure(LEAKY)
    assert CANARY not in out, [line for line in out.splitlines() if CANARY in line]


def test_stages_ports_and_variable_names_are_kept():
    result = parsed(LEAKY)
    assert result["global_args"] == ["BASE_TAG", "REGISTRY"]
    build, web = result["stages"]
    assert build == {"from": "eclipse-temurin:${BASE_TAG}", "name": "build",
                     "env": ["SMTP_AUTH", "GREETING", "ESCAPED", "LEGACY_NAME", "MULTI"],
                     "expose": ["8080", "9090/udp", "${PORT}"]}
    assert web == {"from": "nginx:1.27", "arg": ["TOKEN", "MODE"]}
    assert {"RUN", "COPY", "LABEL", "CMD", "HEALTHCHECK"} <= set(result["omitted"])


def test_backtick_escape_directive_is_honoured():
    text = f"# escape=`\nFROM windows\nRUN echo `\n  ENV {CANARY}=1\nENV PATH_DIR=C:\\data\\ OTHER=2\n"
    out = dockerfile_structure(text)
    assert CANARY not in out
    assert yaml.safe_load(out)["stages"][0]["env"] == ["PATH_DIR", "OTHER"]


def test_windows_line_endings_work_with_heredoc():
    text = f"FROM alpine\r\nRUN <<EOF\r\nENV {CANARY}=1\r\nEOF\r\nENV AFTER=1\r\n"
    out = dockerfile_structure(text)
    assert CANARY not in out and yaml.safe_load(out)["stages"][0]["env"] == ["AFTER"]


def test_here_string_is_not_a_heredoc():
    text = "FROM alpine\nRUN cat <<< word\nENV AFTER=1\n"
    assert parsed(text)["stages"][0]["env"] == ["AFTER"]


def test_credentials_in_the_base_image_are_hidden_even_with_masking_off():
    out = dockerfile_structure(f"FROM user:{CANARY}@registry.example.org/app\n", categories=())
    assert CANARY not in out


@pytest.mark.parametrize("text", [
    f"FROM alpine\nRUN <<EOF\n{CANARY}\n",                    # heredoc без конца
    f"FROM alpine\nRUN cat <<123\n{CANARY}\n123\n",           # непонятный heredoc
    f'FROM alpine\nENV A="{CANARY}\n',                        # незакрытая кавычка
    f"FROM alpine\nENV A=1 {CANARY}\n",                       # слово без «=» там, где ждут пары
    f"FROM alpine\n{CANARY} something\n",                     # неизвестная инструкция
    f"# просто текст {CANARY}\n",                             # нет FROM
])
def test_anything_unclear_is_refused_without_content(text):
    with pytest.raises(StructureError) as error:
        dockerfile_structure(text)
    assert CANARY not in str(error.value) and error.value.__cause__ is None


def test_too_large_dockerfile_is_refused():
    with pytest.raises(StructureError, match="большой"):
        dockerfile_structure("FROM a\n#" + "x" * MAX_INPUT_CHARS)
