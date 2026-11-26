"""Точка входа `architect`: диспетчер режимов (spec 003, задача A2, ADR 0011)."""
import subprocess
import sys

BLOCK_LITELLM = "import sys; sys.modules['litellm'] = None; "   # так import litellm падает, как без extra [agent]


def run(code):
    return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)


def test_importing_the_dispatcher_does_not_load_the_llm_side():
    done = run("import sys, architect.main; "
               "bad = [m for m in ('litellm', 'architect.cli.llm', 'architect.cli.agent', 'architect.cli.app') "
               "if m in sys.modules]; assert not bad, bad")
    assert done.returncode == 0, done.stderr[-300:]


def test_without_extra_agent_commands_explain_how_to_install_instead_of_a_traceback():
    done = run(BLOCK_LITELLM + "from architect.main import main; sys.exit(main(['analyze']))")
    assert done.returncode == 1
    assert "architect-agent[agent]" in done.stderr and "Traceback" not in done.stderr


def test_help_works_and_lists_commands_when_extra_is_installed():
    done = subprocess.run([sys.executable, "-m", "architect", "--help"], capture_output=True, text=True)
    assert done.returncode == 0 and "validate" in done.stdout and "increment" in done.stdout


def test_unknown_command_is_usage_error_code_2():
    done = subprocess.run([sys.executable, "-m", "architect", "deploy"], capture_output=True, text=True)
    assert done.returncode == 2


def test_mcp_subcommand_is_routed_without_loading_litellm():
    # серверная часть появится в задаче B2; сейчас важно лишь, что маршрут не требует litellm
    done = run(BLOCK_LITELLM + "from architect.main import main; sys.argv = ['architect']; "
               "import contextlib, io\n"
               "try:\n    main(['mcp', '--help'])\nexcept SystemExit as e:\n    assert e.code == 0\n"
               "assert 'architect.cli.llm' not in sys.modules and 'architect.mcp_server.server' in sys.modules")
    assert "Traceback" not in done.stderr and done.returncode == 0, done.stderr[-300:]
