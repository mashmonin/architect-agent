"""Общее для тестов MCP-сервера: фиксированный проект, фейковый удалённый Structurizr, запуск сервера."""
import json
import sys
from contextlib import contextmanager
from pathlib import Path

import yaml

from architect.core.mcp_client import McpSession

HERE = Path(__file__).parent
FAKE_REMOTE = str(HERE / "fake_structurizr_server.py")
REAL = ["Zorblax", "ivan@zorblax.example", "10.0.0.5", "Sup3rS3cret"]
WORKSPACE = 'workspace "Zorblax" "Клиника" {\n    model {\n        !include "domains/model.dsl"\n    }\n}\n'
MODEL = ('        zorblax = softwareSystem "Zorblax" "Почта ivan@zorblax.example, password=Sup3rS3cret"\n'
         '        // сервер 10.0.0.5\n')


def make_env(tmp_path):
    project = tmp_path / "proj"
    (project / "structurizr" / "domains").mkdir(parents=True)
    (project / "structurizr" / "workspace.dsl").write_text(WORKSPACE, encoding="utf-8")
    (project / "structurizr" / "domains" / "model.dsl").write_text(MODEL, encoding="utf-8")
    (tmp_path / "terms.yaml").write_text("names:\n  - Zorblax\n", encoding="utf-8")

    class Env:
        pass
    e = Env()
    e.project, e.root = project, tmp_path
    e.record = tmp_path / "received.jsonl"
    e.config = tmp_path / "architect.yaml"

    def write_config(masking=None, command=sys.executable, args=None):
        data = {"masking": masking if masking is not None else {"terms_file": "terms.yaml"},
                "mcp": {"structurizr": {"command": command,
                                        "args": args if args is not None else [FAKE_REMOTE, "--record", str(e.record)],
                                        "timeout": 30}}}
        e.config.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    e.write_config = write_config
    write_config()
    e.received = lambda: ([json.loads(l) for l in e.record.read_text(encoding="utf-8").splitlines()]
                          if e.record.exists() else [])
    return e


@contextmanager
def serve(env, *flags, config=True, project=None):
    """Запустить `architect mcp` отдельным процессом без litellm и подключиться к нему клиентом."""
    argv = ["mcp", "--project", str(project or env.project), *flags]
    if config:
        argv += ["--config", str(env.config)]
    code = ("import sys; sys.modules['litellm'] = None; from architect.main import main; "
            f"sys.exit(main({argv!r}))")
    with McpSession(sys.executable, ["-c", code], timeout=60) as session:
        yield session


PATH = {"path": "structurizr/workspace.dsl"}