"""`architect doctor`: проверка подключения и ключей без отправки данных проекта (spec 003, C2)."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest

from architect.cli import app
from architect.cli.config import load_config
from architect.cli.doctor import PING, format_checks, run_doctor
from architect.cli.llm import LLMError, Reply

SECRET = "sk-Sup3rS3cretKeyValue1234567890"


# ---- настоящий локальный «прокси», который записывает все запросы ----

@pytest.fixture
def proxy_server():
    log = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            log.append(("GET", self.path))
            if self.path == "/api/v1/models":
                body = json.dumps({"data": [{"id": "GigaChat-3-Pro"}, {"id": "GigaChat-2"}]}).encode()
                self.send_response(200)
            else:
                body, _ = b"{}", self.send_response(404)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            log.append(("POST", self.path, self.rfile.read(length).decode("utf-8", "replace")))
            self.send_response(500)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    class Info:
        base = f"http://127.0.0.1:{server.server_port}/api/v1"
        requests = log
    yield Info
    server.shutdown()


def write_config(tmp_path, body, default="gigachat-proxy/GigaChat-3-Pro"):
    path = tmp_path / "architect.yaml"
    path.write_text(f"default_model: {default}\n{body}", encoding="utf-8")
    return path


def proxy_models(base):
    return f'models:\n  "gigachat-proxy/*":\n    api_base: {base}\n'


# ---- внедряемые зависимости для тестов логики ----

class Net:
    """Подмена httpx.get / tcp / chat / which: запоминают, что их просили сделать."""

    def __init__(self, models=("GigaChat-3-Pro",), status=200, error=None, tcp=True, which="/usr/bin/npx", ping=None):
        self.gets, self.chats, self.tcps = [], [], []
        self._models, self._status, self._error, self._tcp, self._which, self._ping = models, status, error, tcp, which, ping

    def http_get(self, url, **kw):
        self.gets.append((url, kw))
        if self._error:
            raise self._error
        return httpx.Response(self._status, json={"data": [{"id": m} for m in self._models]})

    def tcp_check(self, host, port):
        self.tcps.append((host, port))
        return self._tcp

    def chat(self, model, messages, **kw):
        self.chats.append((model, messages, kw))
        if self._ping:
            raise self._ping
        return Reply("pong")

    def which(self, command):
        return self._which

    def deps(self, **extra):
        return dict(http_get=self.http_get, tcp_check=self.tcp_check, chat=self.chat, which=self.which, **extra)


def checks(tmp_path, body, default="gigachat-proxy/GigaChat-3-Pro", net=None, env=None, **options):
    cfg = load_config(write_config(tmp_path, body, default))
    net = net or Net()
    result = run_doctor(cfg, environ=env if env is not None else {}, **net.deps(), **options)
    return result, net


def statuses(result):
    return [c.status for c in result]


def find(result, text):
    return next(c for c in result if text in c.title)


# ---- прокси ----

PROXY = proxy_models("http://localhost:8081/api/v1")


def test_healthy_proxy_is_ok_and_only_the_model_list_is_requested(tmp_path):
    result, net = checks(tmp_path, PROXY)
    assert find(result, "GigaChat-3-Pro").status == "ok"
    assert [url for url, _ in net.gets] == ["http://localhost:8081/api/v1/models"] and net.chats == []


def test_unreachable_proxy_is_a_failure_for_the_default_model_with_a_concrete_hint(tmp_path):
    result, _ = checks(tmp_path, PROXY, net=Net(error=httpx.ConnectError("refused")))
    check = find(result, "GigaChat-3-Pro")
    assert check.status == "fail" and "docker ps" in check.hint and "VPN" in check.hint


def test_tls_problem_points_at_ca_bundle(tmp_path):
    result, _ = checks(tmp_path, PROXY, net=Net(error=httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] bad cert")))
    assert "ca_bundle" in find(result, "GigaChat-3-Pro").hint


def test_ca_bundle_is_used_for_the_check(tmp_path):
    (tmp_path / "ca.pem").write_text("pem", encoding="utf-8")
    body = f'models:\n  "gigachat-proxy/*":\n    api_base: https://p/api/v1\n    ca_bundle: ca.pem\n'
    _, net = checks(tmp_path, body)
    assert net.gets[0][1]["verify"] == str((tmp_path / "ca.pem").resolve())


def test_model_missing_from_the_proxy_list_is_a_failure_that_shows_what_is_available(tmp_path):
    result, _ = checks(tmp_path, PROXY, default="gigachat-proxy/Nope", net=Net(models=("GigaChat-2", "GigaChat-3-Pro")))
    check = find(result, "Nope")
    assert check.status == "fail" and "GigaChat-2" in check.hint


def test_http_error_from_the_proxy_is_reported(tmp_path):
    result, _ = checks(tmp_path, PROXY, net=Net(status=502))
    assert find(result, "GigaChat-3-Pro").status == "fail" and "502" in find(result, "GigaChat-3-Pro").detail


# ---- серьёзность зависит от роли модели ----

def test_a_problem_with_a_fallback_model_is_only_a_warning(tmp_path):
    body = PROXY + 'routes:\n  validate:\n    model: gigachat-proxy/GigaChat-3-Pro\n    fallback: [gigachat-proxy/Nope]\n'
    result, _ = checks(tmp_path, body)
    assert find(result, "GigaChat-3-Pro").status == "ok" and find(result, "Nope").status == "warn"
    assert "запасная" in find(result, "Nope").title


def test_every_model_of_the_config_is_checked_once(tmp_path):
    body = PROXY + 'routes:\n  validate:\n    model: gigachat-proxy/GigaChat-3-Pro\n    fallback: [gigachat-proxy/GigaChat-2]\n  analyze:\n    model: gigachat-proxy/GigaChat-2\n'
    result, _ = checks(tmp_path, body, net=Net(models=("GigaChat-3-Pro", "GigaChat-2")))
    titles = [c.title for c in result if "gigachat-proxy" in c.title]
    assert len(titles) == 2 and len(set(titles)) == 2


# ---- ключи провайдеров ----

KEYED = 'models:\n  "openrouter/*":\n    api_key_env: MY_OR_KEY\n'


def test_missing_key_variable_is_named_and_is_a_failure_for_the_default_model(tmp_path):
    result, _ = checks(tmp_path, KEYED, default="openrouter/m", env={})
    check = find(result, "openrouter/m")
    assert check.status == "fail" and "MY_OR_KEY" in check.detail + check.hint and ".env" in check.hint


def test_present_key_is_ok_and_its_value_is_never_printed(tmp_path):
    result, _ = checks(tmp_path, KEYED, default="openrouter/m", env={"MY_OR_KEY": SECRET})
    assert find(result, "openrouter/m").status == "ok"
    assert SECRET not in format_checks(result)


def test_provider_default_variable_is_checked_through_litellm_when_no_api_key_env(tmp_path, monkeypatch):
    from architect.cli import llm
    monkeypatch.setattr(llm, "_missing_key_message", lambda model: "Для модели m не задан ключ: переменная окружения OPENROUTER_API_KEY. Задайте её")
    result, _ = checks(tmp_path, "", default="openrouter/m")
    assert find(result, "openrouter/m").status == "fail" and "OPENROUTER_API_KEY" in find(result, "openrouter/m").detail


def test_local_server_is_checked_by_connecting_not_by_asking_for_a_key(tmp_path):
    body = 'models:\n  "ollama/*":\n    api_base: http://localhost:11434\n'
    result, net = checks(tmp_path, body, default="ollama/llama3.1", net=Net(tcp=False))
    assert net.tcps == [("localhost", 11434)] and find(result, "ollama/llama3.1").status == "fail"
    result, _ = checks(tmp_path, body, default="ollama/llama3.1", net=Net(tcp=True))
    assert find(result, "ollama/llama3.1").status == "ok"


# ---- --ping: единственный случай, когда модели что-то отправляется ----

def test_no_model_is_called_unless_ping_is_asked_for(tmp_path):
    _, net = checks(tmp_path, KEYED, default="openrouter/m", env={"MY_OR_KEY": SECRET})
    assert net.chats == []


def test_ping_sends_only_the_fixed_text_with_the_models_own_settings(tmp_path):
    _, net = checks(tmp_path, KEYED, default="openrouter/m", env={"MY_OR_KEY": SECRET}, ping=True)
    (model, messages, kw), = net.chats
    assert model == "openrouter/m" and messages == [{"role": "user", "content": PING}] and kw["api_key"] == SECRET


def test_failed_ping_is_reported_without_the_key(tmp_path):
    net = Net(ping=LLMError("401 Unauthorized"))
    result, _ = checks(tmp_path, KEYED, default="openrouter/m", env={"MY_OR_KEY": SECRET}, net=net, ping=True)
    check = find(result, "openrouter/m")
    assert check.status == "fail" and "401" in check.detail and SECRET not in format_checks(result)


def test_ping_is_skipped_when_the_basic_check_already_failed(tmp_path):
    _, net = checks(tmp_path, KEYED, default="openrouter/m", env={}, ping=True)
    assert net.chats == []


# ---- маскирование, MCP, промпты, .env ----

def test_empty_dictionary_with_names_enabled_is_a_warning(tmp_path):
    result, _ = checks(tmp_path, PROXY)
    assert find(result, "Маскирование").status == "warn" and "словарь" in find(result, "Маскирование").detail.lower()


def test_working_dictionary_is_ok_and_shows_counts_not_words(tmp_path):
    (tmp_path / "terms.yaml").write_text("names:\n  - СекретноеНазвание\n", encoding="utf-8")
    result, _ = checks(tmp_path, PROXY + "masking:\n  terms_file: terms.yaml\n")
    check = find(result, "Маскирование")
    assert check.status == "ok" and "СекретноеНазвание" not in format_checks(result) and "1" in check.detail


def test_broken_dictionary_is_a_failure(tmp_path):
    (tmp_path / "terms.yaml").write_text("nmaes: [x]\n", encoding="utf-8")
    result, _ = checks(tmp_path, PROXY + "masking:\n  terms_file: terms.yaml\n")
    assert find(result, "Маскирование").status == "fail"


def test_missing_npx_is_a_warning_because_the_cli_degrades_gracefully(tmp_path):
    result, _ = checks(tmp_path, PROXY + "mcp:\n  structurizr: {}\n", net=Net(which=None))
    check = find(result, "MCP")
    assert check.status == "warn" and "Node" in check.hint


def test_mcp_section_absent_means_not_used(tmp_path):
    assert find(checks(tmp_path, PROXY)[0], "MCP").status == "ok"


def test_remote_handshake_is_opt_in(tmp_path):
    opened = []
    fake = lambda cfg: opened.append(cfg) or ["validate", "inspect"]
    checks(tmp_path, PROXY + "mcp:\n  structurizr: {}\n", open_remote=fake)
    assert opened == []
    result, _ = checks(tmp_path, PROXY + "mcp:\n  structurizr: {}\n", open_remote=fake, remote=True)
    assert len(opened) == 1 and "validate" in find(result, "MCP").detail


def test_remote_handshake_failure_is_a_warning(tmp_path):
    def broken(cfg):
        raise RuntimeError("нет сети")
    result, _ = checks(tmp_path, PROXY + "mcp:\n  structurizr: {}\n", open_remote=broken, remote=True)
    assert find(result, "MCP").status == "warn"


def test_dotenv_names_are_listed_but_never_values(tmp_path):
    (tmp_path / ".env").write_text(f"MY_OR_KEY={SECRET}\n", encoding="utf-8")
    result, _ = checks(tmp_path, PROXY, env_loaded=["MY_OR_KEY"], env_files=[tmp_path / ".env"])
    text = format_checks(result)
    assert "MY_OR_KEY" in text and ".env" in text and SECRET not in text


def test_without_a_dotenv_file_it_says_keys_come_from_the_environment(tmp_path):
    result, _ = checks(tmp_path, PROXY, env_files=[tmp_path / ".env"])
    assert "окружения" in find(result, ".env").detail


# ---- вывод ----

def test_report_has_icons_hints_and_a_summary(tmp_path):
    result, _ = checks(tmp_path, PROXY, net=Net(error=httpx.ConnectError("refused")))
    text = format_checks(result)
    assert "❌" in text and "→" in text and "Итого" in text


# ---- сквозные: настоящая команда и настоящий HTTP на локальный сервер ----

def run(capsys, *argv):
    code = app.main(["doctor", *argv])
    out = capsys.readouterr()
    return code, out.out, out.err


def test_end_to_end_against_a_real_local_server_sends_only_get_models(tmp_path, proxy_server, capsys):
    cfg = write_config(tmp_path, proxy_models(proxy_server.base))
    code, out, _ = run(capsys, "--config", str(cfg))
    assert code == 0 and "GigaChat-3-Pro" in out
    assert proxy_server.requests == [("GET", "/api/v1/models")]          # ни одного POST: сообщений не уходило


def test_end_to_end_ping_posts_only_the_fixed_text(tmp_path, proxy_server, capsys):
    cfg = write_config(tmp_path, proxy_models(proxy_server.base))
    run(capsys, "--config", str(cfg), "--ping")
    posts = [r for r in proxy_server.requests if r[0] == "POST"]
    assert posts and PING in posts[0][2] and "structurizr" not in posts[0][2]


def test_end_to_end_unreachable_proxy_exit_code_is_1(tmp_path, capsys):
    cfg = write_config(tmp_path, proxy_models("http://127.0.0.1:9/api/v1"))        # порт 9 никто не слушает
    code, out, _ = run(capsys, "--config", str(cfg))
    assert code == 1 and "❌" in out


def test_bad_config_is_a_failure_with_a_readable_message_not_a_traceback(tmp_path, capsys):
    cfg = tmp_path / "architect.yaml"
    cfg.write_text("default_model: gigachat-proxy/X\n", encoding="utf-8")           # прокси без адреса
    code, out, err = run(capsys, "--config", str(cfg))
    assert code == 1 and "Traceback" not in out + err and "api_base" in out + err


def test_missing_config_file_is_a_failure(tmp_path, capsys):
    code, out, err = run(capsys, "--config", str(tmp_path / "нет.yaml"))
    assert code == 1 and "не найден" in out + err


def test_doctor_needs_no_project_and_reads_no_project_files(tmp_path, proxy_server, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "secret.dsl").write_text("password=" + SECRET, encoding="utf-8")
    cfg = write_config(tmp_path, proxy_models(proxy_server.base))
    code, out, err = run(capsys, "--config", str(cfg))
    assert SECRET not in out + err and all(SECRET not in str(r) for r in proxy_server.requests)


# ---- переносимость (spec 011, задача 2) ----

def test_found_command_is_printed_with_its_full_path(tmp_path):
    result, _ = checks(tmp_path, PROXY + "mcp:\n  structurizr: {}\n", net=Net(which="/usr/local/bin/npx"))
    assert "npx → /usr/local/bin/npx" in find(result, "MCP").detail


def test_missing_command_hint_names_the_local_file_not_the_portable_one(tmp_path):
    result, _ = checks(tmp_path, PROXY + "mcp:\n  structurizr: {}\n", net=Net(which=None))
    hint = find(result, "MCP").hint
    assert "architect.local.yaml" in hint and "mcp.structurizr.command" in hint


def test_machine_path_in_the_portable_config_is_a_warning_with_the_key_and_the_fix(tmp_path):
    body = PROXY + "mcp:\n  structurizr:\n    command: /Users/ivan/.local/bin/npx\n    args: [-y, ~/x]\n"
    cfg = write_config(tmp_path, body)
    result = run_doctor(load_config(cfg), config_path=cfg, environ={}, **Net().deps())
    config = find(result, "Конфиг")
    assert config.status == "warn"
    assert "mcp.structurizr.command" in config.detail and "mcp.structurizr.args.1" in config.detail
    assert "architect.local.yaml" in config.hint
    assert "http" not in config.detail  # api_base — адрес, а не путь: не ругаемся


def test_portable_config_without_machine_paths_is_ok(tmp_path):
    cfg = write_config(tmp_path, PROXY + "mcp:\n  structurizr:\n    command: npx\n")
    result = run_doctor(load_config(cfg), config_path=cfg, environ={}, **Net().deps())
    assert find(result, "Конфиг").status == "ok"


def test_machine_path_in_the_local_layer_is_fine_and_the_layer_is_named(tmp_path):
    cfg = write_config(tmp_path, PROXY + "mcp:\n  structurizr:\n    command: npx\n")
    (tmp_path / "architect.local.yaml").write_text("mcp:\n  structurizr:\n    command: /opt/node/bin/npx\n", encoding="utf-8")
    result = run_doctor(load_config(cfg), config_path=cfg, environ={}, **Net(which="/opt/node/bin/npx").deps())
    config = find(result, "Конфиг")
    assert config.status == "ok" and "architect.local.yaml" in config.detail
