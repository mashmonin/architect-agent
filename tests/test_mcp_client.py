"""McpSession на фейковом stdio-сервере (spec 001, задача 6в) — без сети."""
import sys
import time
from pathlib import Path

import pytest

from architect.core.mcp_client import McpError, McpSession

FAKE = [str(Path(__file__).parent / "fake_mcp_server.py")]


def session(timeout=30, **kw):
    return McpSession(sys.executable, FAKE, timeout=timeout, **kw)


def test_connects_lists_tools_and_calls():
    with session() as mcp:
        assert {"validate", "inspect", "slow"} <= set(mcp.tool_names)
        ok = mcp.call("validate", {"dsl": "ok model"})
        assert ok.text == "OK" and ok.is_error is False
        bad = mcp.call("validate", {"dsl": "bad model"})
        assert "does not exist at line 2" in bad.text


def test_tool_error_is_reported_not_raised():
    with session() as mcp:
        result = mcp.call("inspect", {"dsl": "x"})
        assert result.is_error is True and "inspect" in result.text  # текст исключения SDK 2.x скрывает сам


def test_several_calls_in_one_session():
    with session() as mcp:
        assert [mcp.call("validate", {"dsl": "ok"}).text for _ in range(3)] == ["OK"] * 3


def test_call_timeout_raises_clear_error_and_session_survives():
    with session() as mcp:
        started = time.time()
        with pytest.raises(McpError, match="не ответил за 1"):
            mcp.call("slow", {"dsl": "x"}, timeout=1)
        assert time.time() - started < 10
        assert mcp.call("validate", {"dsl": "ok"}).text == "OK"   # после таймаута сессия жива


def test_unknown_command_is_clear_error():
    with pytest.raises(McpError, match="Не удалось подключиться"):
        with McpSession("/нет/такой/команды", [], timeout=15):
            pass


def test_server_that_exits_immediately_is_clear_error():
    with pytest.raises(McpError):
        with McpSession(sys.executable, ["-c", "import sys; sys.exit(3)"], timeout=15):
            pass


def test_server_that_never_answers_times_out():
    started = time.time()
    with pytest.raises(McpError, match="не ответил"):
        with McpSession(sys.executable, ["-c", "import time; time.sleep(60)"], timeout=2):
            pass
    assert time.time() - started < 20


def test_exit_stops_background_thread():
    mcp = session()
    with mcp:
        thread = mcp._thread
        assert thread.is_alive()
    assert not thread.is_alive()


def test_call_after_exit_is_error():
    mcp = session()
    with mcp:
        pass
    with pytest.raises(McpError, match="не открыта"):
        mcp.call("validate", {"dsl": "ok"})


def test_server_without_prompts_gives_an_empty_list_not_an_error():
    with session() as mcp:
        assert mcp.prompts == []
