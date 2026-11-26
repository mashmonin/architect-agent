"""Хук-сторож `architect guard` для Claude Code (spec 003, задача B6, ADR 0011).

Протокол (по документации Claude Code, B4): JSON со stdin — tool_name, tool_input.file_path, cwd;
код выхода 2 блокирует вызов, текст из stderr видит модель.
"""
import io
import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from architect.core import guard

REPO = Path(__file__).resolve().parents[1]
SECRET = "Sup3rS3cret"
EMAIL = "ivan@zorblax.example"


def hook_input(path, cwd, tool="Read"):
    return json.dumps({"hook_event_name": "PreToolUse", "tool_name": tool, "cwd": str(cwd),
                       "tool_input": {"file_path": str(path)}})


def run_guard(payload, capsys, argv=()):
    code = guard.main(list(argv), stdin=io.StringIO(payload))
    out = capsys.readouterr()
    return code, out.out, out.err


@pytest.fixture
def project(tmp_path):
    return tmp_path


def make(project, name, text):
    path = project / name
    path.write_text(text, encoding="utf-8")
    return path


# ---- блокировка ----

def test_blocks_reading_a_file_with_a_secret_and_says_which_lines(project, capsys):
    path = make(project, "model.dsl", f'a = softwareSystem "x"\nx = "password={SECRET}"\n')
    code, out, err = run_guard(hook_input(path, project), capsys)
    assert code == 2 and "заблокировано" in err and "строк" in err and "2" in err
    assert out == ""


def test_the_message_never_contains_a_value(project, capsys):
    path = make(project, "model.dsl", f"password={SECRET}\nmail {EMAIL}\n")
    _, out, err = run_guard(hook_input(path, project), capsys)
    assert SECRET not in out + err and EMAIL not in out + err


def test_the_message_tells_what_to_do_next(project, capsys):
    path = make(project, "a.dsl", f"password={SECRET}\n")
    _, _, err = run_guard(hook_input(path, project), capsys)
    assert "architect scan" in err


@pytest.mark.parametrize("name", [".env", "server.pem", "settings.yaml", "notes"])
def test_files_are_guarded_whatever_their_extension(project, capsys, name):
    path = make(project, name, f"API_KEY={SECRET}\n")
    code, _, _ = run_guard(hook_input(path, project), capsys)
    assert code == 2, name


def test_a_private_key_block_is_blocked(project, capsys):
    path = make(project, "id_rsa", "-----BEGIN RSA PRIVATE KEY-----\nMIIEabc\n-----END RSA PRIVATE KEY-----\n")
    assert run_guard(hook_input(path, project), capsys)[0] == 2


def test_files_outside_the_project_are_guarded_too(project, tmp_path_factory, capsys):
    elsewhere = tmp_path_factory.mktemp("home")
    path = make(elsewhere, "creds.txt", f"token={SECRET}\n")
    assert run_guard(hook_input(path, project), capsys)[0] == 2


# ---- пропуск ----

def test_clean_file_is_allowed_silently(project, capsys):
    path = make(project, "a.dsl", 'a = softwareSystem "x"\n')
    assert run_guard(hook_input(path, project), capsys) == (0, "", "")


def test_only_secrets_block_emails_and_names_do_not(project, capsys):
    path = make(project, "a.dsl", f'a = softwareSystem "Zorblax" "{EMAIL}, 10.0.0.5"\n')
    assert run_guard(hook_input(path, project), capsys)[0] == 0


@pytest.mark.parametrize("kind", ["missing", "directory", "binary"])
def test_nothing_to_read_means_nothing_to_block(project, capsys, kind):
    if kind == "missing":
        path = project / "нет.txt"
    elif kind == "directory":
        path = project / "sub"
        path.mkdir()
    else:
        path = project / "blob.bin"
        path.write_bytes(b"\x00\x01password=" + SECRET.encode() + b"\x00")
    assert run_guard(hook_input(path, project), capsys)[0] == 0


def test_other_tools_are_not_its_business(project, capsys):
    path = make(project, "a.txt", f"password={SECRET}\n")
    assert run_guard(hook_input(path, project, tool="Grep"), capsys)[0] == 0


def test_read_without_a_file_path_is_allowed(project, capsys):
    payload = json.dumps({"tool_name": "Read", "cwd": str(project), "tool_input": {}})
    assert run_guard(payload, capsys)[0] == 0


# ---- настройки проекта ----

def test_project_config_can_switch_secret_protection_off(project, capsys):
    (project / "architect.yaml").write_text(yaml.safe_dump({"masking": {"categories": ["personal"]}}), encoding="utf-8")
    path = make(project, "a.txt", f"password={SECRET}\n")
    assert run_guard(hook_input(path, project), capsys)[0] == 0      # осознанный отказ пользователя


def test_broken_project_config_is_not_a_reason_to_let_everything_through(project, capsys):
    (project / "architect.yaml").write_text("masking:\n  categories: [infrastucture]\n", encoding="utf-8")
    path = make(project, "a.txt", f"password={SECRET}\n")
    code, _, err = run_guard(hook_input(path, project), capsys)
    assert code == 2 and "конфиг" in err.lower() and SECRET not in err


def test_explicit_config_flag(project, capsys, tmp_path_factory):
    cfg = tmp_path_factory.mktemp("cfg") / "c.yaml"
    cfg.write_text(yaml.safe_dump({"masking": {"categories": []}}), encoding="utf-8")
    path = make(project, "a.txt", f"password={SECRET}\n")
    assert run_guard(hook_input(path, project), capsys, argv=["--config", str(cfg)])[0] == 0


# ---- отказоустойчивость: если проверить нельзя — не пропускаем ----

@pytest.mark.parametrize("payload", ["", "это не json", "[1, 2]", '{"tool_name": "Read"}'])
def test_unreadable_hook_input_blocks_instead_of_waving_through(capsys, payload):
    code, _, err = run_guard(payload, capsys)
    # {"tool_name": "Read"} без cwd и file_path — читать нечего; остальное — не удалось разобрать
    assert code == (0 if payload == '{"tool_name": "Read"}' else 2), (payload, err)


def test_only_the_first_chunk_is_scanned_a_documented_limit(project, capsys, monkeypatch):
    monkeypatch.setattr(guard, "MAX_SCAN_BYTES", 64)
    path = make(project, "big.txt", "x" * 200 + f"\npassword={SECRET}\n")
    assert run_guard(hook_input(path, project), capsys)[0] == 0      # секрет за пределом проверки — ограничение сторожа
    path = make(project, "big2.txt", f"password={SECRET}\n" + "x" * 200)
    assert run_guard(hook_input(path, project), capsys)[0] == 2


# ---- сквозной запуск как у хоста ----

def test_end_to_end_as_a_subprocess_without_litellm(project):
    path = make(project, ".env", f"API_KEY={SECRET}\n")
    code = ("import sys; sys.modules['litellm'] = None; from architect.main import main; sys.exit(main(['guard']))")
    done = subprocess.run([sys.executable, "-c", code], input=hook_input(path, project), capture_output=True, text=True)
    assert done.returncode == 2 and "заблокировано" in done.stderr and SECRET not in done.stdout + done.stderr


def test_end_to_end_allows_a_clean_file(project):
    path = make(project, "a.dsl", "workspace {}\n")
    done = subprocess.run([sys.executable, "-m", "architect", "guard"], input=hook_input(path, project),
                          capture_output=True, text=True)
    assert done.returncode == 0 and done.stdout == "" and done.stderr == ""


# ---- пример настроек и документация ----

def test_settings_example_wires_the_hook_to_read_and_blocks_on_failure():
    data = json.loads((REPO / "examples" / "host-mode" / "claude-code.settings.json").read_text(encoding="utf-8"))
    (group,) = data["hooks"]["PreToolUse"]
    assert group["matcher"] == "Read"
    (hook,) = group["hooks"]
    assert hook["type"] == "command" and hook["args"][-2:] == ["architect", "guard"]
    assert hook["onFailure"] == "block"            # иначе сработавший по таймауту хук не блокирует вызов


def test_docs_state_the_limits_of_the_guard_honestly():
    text = (REPO / "docs" / "host-mode.md").read_text(encoding="utf-8")
    for must in ("architect guard", "onFailure", "2.1.295", "@", "Bash", "Grep", "второй рубеж"):
        assert must in text, must


# ---- обычный код не должен блокироваться (найдено при проверке на реальном репозитории) ----

def test_source_code_that_only_reads_keys_is_not_blocked(project, capsys):
    path = make(project, "client.py", 'import os\napi_key = os.environ.get("ZAI_API_KEY", "")\ntoken = None\nself.password = password\n')
    assert run_guard(hook_input(path, project), capsys)[0] == 0


def test_source_code_with_a_quoted_literal_is_still_blocked(project, capsys):
    path = make(project, "settings.py", 'PASSWORD = "hunter2-real"\n')
    assert run_guard(hook_input(path, project), capsys)[0] == 2


def test_shell_and_env_files_keep_the_full_check_because_values_are_unquoted_there(project, capsys):
    assert run_guard(hook_input(make(project, ".env", "DB_PASSWORD=hunter2\n"), project), capsys)[0] == 2
    assert run_guard(hook_input(make(project, "run.sh", "export API_TOKEN=abc123XYZ\n"), project), capsys)[0] == 2


def test_shell_param_expansion_is_not_a_secret(project, capsys):
    path = make(project, "ci.sh", ': "${GH_TOKEN:?GH_TOKEN не задан}"\n')
    assert run_guard(hook_input(path, project), capsys)[0] == 0


def test_documented_limit_unquoted_assignment_in_a_code_file_is_not_seen(project, capsys):
    path = make(project, "odd.py", "password=hunter2\n")      # так в коде не пишут; сторож это не ловит
    assert run_guard(hook_input(path, project), capsys)[0] == 0
