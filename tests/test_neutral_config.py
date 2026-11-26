"""Нейтральный конфиг по умолчанию и корпоративное расширение (spec 003, C3, ADR 0014)."""
from pathlib import Path

import pytest

from hygiene import FORBIDDEN

from architect.cli import app, llm
from architect.cli.config import load_config
from architect.cli.doctor import run_doctor
from architect.cli.llm import Reply
from architect.core.config import DEFAULT_CONFIG, default_config_path

REPO = Path(__file__).resolve().parents[1]
CORPORATE = REPO / "examples" / "corporate-proxy.yaml"


# ---- нейтральный architect.yaml ----

def test_default_config_is_valid_and_points_to_a_local_keyless_model():
    cfg = load_config(DEFAULT_CONFIG)
    assert cfg.default_model.startswith("ollama/")
    assert cfg.settings_for(cfg.default_model).api_base == "http://localhost:11434"


def test_default_config_has_no_corporate_names_addresses_or_keys():
    text = DEFAULT_CONFIG.read_text(encoding="utf-8").lower()
    for corporate in ("gigachat", "8081", "gigachat-proxy", *FORBIDDEN):
        assert corporate not in text, corporate
    assert "api_key:" not in text and "sk-" not in text           # ключей в конфиге нет, только имена переменных


def test_default_config_keeps_the_safe_defaults_for_masking_and_mcp():
    cfg = load_config(DEFAULT_CONFIG)
    assert cfg.masking.categories and "secrets" in cfg.masking.categories and cfg.mcp is not None


def test_default_config_documents_how_to_switch_provider_and_where_the_corporate_example_is():
    text = DEFAULT_CONFIG.read_text(encoding="utf-8")
    assert "examples/corporate-proxy.yaml" in text and "ARCHITECT_CONFIG" in text and "OPENROUTER_API_KEY" in text


def test_doctor_explains_what_to_do_when_ollama_is_not_running():
    cfg = load_config(DEFAULT_CONFIG)
    result = run_doctor(cfg, environ={}, tcp_check=lambda host, port: False, which=lambda c: "/usr/bin/npx")
    model = next(c for c in result if cfg.default_model in c.title)
    assert model.status == "fail" and "ollama serve" in model.hint


# ---- корпоративное расширение ----

def test_corporate_example_is_a_working_config_with_the_proxy_as_default():
    cfg = load_config(CORPORATE)
    assert cfg.default_model.startswith("gigachat-proxy/")
    assert cfg.settings_for(cfg.default_model).api_base == "http://localhost:8081/api/v1"


def test_corporate_example_explains_the_certificate_chain_and_vpn():
    text = CORPORATE.read_text(encoding="utf-8")
    assert "ca_bundle" in text and "VPN" in text and "ARCHITECT_CONFIG" in text


def test_adrs_for_the_corporate_proxy_are_marked_optional():
    for name in ("0003-corporate-proxy.md", "0004-gigachat-proxy-adapter.md"):
        head = (REPO / "specs" / "decisions" / name).read_text(encoding="utf-8").splitlines()[2]
        assert "необязательное расширение" in head and "0014" in head, name
    assert (REPO / "specs" / "decisions" / "0014-neutral-default-config.md").is_file()


# ---- ARCHITECT_CONFIG ----

def test_default_path_is_the_repository_config_unless_the_variable_is_set(monkeypatch):
    monkeypatch.delenv("ARCHITECT_CONFIG", raising=False)
    assert default_config_path() == DEFAULT_CONFIG
    monkeypatch.setenv("ARCHITECT_CONFIG", "/tmp/мой.yaml")
    assert default_config_path() == Path("/tmp/мой.yaml")


@pytest.fixture
def project(tmp_path):
    (tmp_path / "proj").mkdir()
    return tmp_path / "proj"


def spy_chat(monkeypatch):
    seen = []

    def chat(model, messages, **kw):
        seen.append((model, kw))
        return Reply("ок")
    monkeypatch.setattr(llm, "chat", chat)
    return seen


def test_cli_uses_architect_config_when_no_config_flag_is_given(project, monkeypatch, capsys):
    monkeypatch.setenv("ARCHITECT_CONFIG", str(CORPORATE))
    seen = spy_chat(monkeypatch)
    assert app.main(["analyze", "--project", str(project)]) == 0
    assert seen[0][0].startswith("gigachat-proxy/") and seen[0][1]["api_base"] == "http://localhost:8081/api/v1"


def test_explicit_config_flag_beats_the_variable(project, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ARCHITECT_CONFIG", str(CORPORATE))
    other = tmp_path / "other.yaml"
    other.write_text("default_model: openai/gpt-x\nmodels:\n  \"openai/*\":\n    api_base: http://localhost:1234/v1\n", encoding="utf-8")
    seen = spy_chat(monkeypatch)
    assert app.main(["analyze", "--project", str(project), "--config", str(other)]) == 0
    assert seen[0][0] == "openai/gpt-x"


def test_doctor_and_scan_also_follow_the_variable(project, monkeypatch, capsys):
    from architect.core import scan
    monkeypatch.setenv("ARCHITECT_CONFIG", str(project.parent / "нет.yaml"))     # несуществующий: у scan — значения по умолчанию
    (project / "a.txt").write_text("password=Sup3rS3cret1", encoding="utf-8")
    assert scan.main([str(project)]) == 1
    code = app.main(["doctor"])
    assert code == 1 and "не найден" in capsys.readouterr().out
