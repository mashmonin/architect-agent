"""Тесты перевода формата для прокси GigaChat (ADR 0004) — без сети."""
import json

from architect.cli.llm import _as_json, _to_proxy_message


def test_plain_text_result_is_wrapped_in_json():
    wrapped = _as_json("workspace {}")
    assert json.loads(wrapped) == {"result": "workspace {}"}


def test_json_result_is_kept_as_is():
    assert _as_json('{"temp": 1}') == '{"temp": 1}'


def test_tool_message_becomes_function_message():
    m = {"role": "tool", "tool_call_id": "c1", "name": "read_file", "content": "текст"}
    out = _to_proxy_message(m)
    assert out["role"] == "function" and out["name"] == "read_file"
    assert json.loads(out["content"]) == {"result": "текст"}


def test_assistant_tool_calls_become_function_call_with_object_arguments():
    m = {"role": "assistant", "content": "", "tool_calls": [
        {"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": '{"path": "a"}'}}]}
    out = _to_proxy_message(m)
    assert out["function_call"] == {"name": "read_file", "arguments": {"path": "a"}}
    assert "tool_calls" not in out


def test_ordinary_message_is_unchanged():
    m = {"role": "user", "content": "привет"}
    assert _to_proxy_message(m) == m
