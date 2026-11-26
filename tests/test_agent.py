"""Тесты цикла агента на фейковой LLM — без сети (задача 3)."""
import json

from architect.cli.agent import run_agent
from architect.cli.llm import Function, Reply, ToolCall


class FakeLLM:
    """Выдаёт заготовленные ответы по очереди и запоминает, что ей отправляли."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []  # снимок messages при каждом вызове

    def __call__(self, model, messages, api_base=None, tools=None, **kw):
        self.calls.append(list(messages))
        return self.replies.pop(0)


def ask_file(path, call_id="c1"):
    """Ответ модели «прочитай файл path»."""
    return Reply(None, [ToolCall(call_id, Function("read_file", json.dumps({"path": path})))])


def run(fake, project, max_steps=10):
    return run_agent("fake", [{"role": "user", "content": "q"}], project, max_steps=max_steps, chat=fake)


def test_answer_without_tools(tmp_path):
    fake = FakeLLM(Reply("готово"))
    assert run(fake, tmp_path) == "готово"
    assert len(fake.calls) == 1


def test_reads_file_and_returns_result_to_model(tmp_path):
    (tmp_path / "a.dsl").write_text("workspace {}", encoding="utf-8")
    fake = FakeLLM(ask_file("a.dsl"), Reply("файл прочитан"))
    assert run(fake, tmp_path) == "файл прочитан"
    # на втором вызове модель должна увидеть запрос инструмента и его результат
    roles = [m["role"] for m in fake.calls[1]]
    assert roles == ["user", "assistant", "tool"]
    tool_msg = fake.calls[1][2]
    assert tool_msg["content"] == "workspace {}"
    assert tool_msg["tool_call_id"] == "c1" and tool_msg["name"] == "read_file"


def test_sandbox_blocks_path_outside_project(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    (tmp_path / "secret.txt").write_text("секрет", encoding="utf-8")
    fake = FakeLLM(ask_file("../secret.txt"), Reply("не вышло"))
    run(fake, project)
    result = fake.calls[1][2]["content"]
    assert "вне директории проекта" in result
    assert "секрет" not in result


def test_sandbox_blocks_absolute_path(tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("секрет", encoding="utf-8")
    project = tmp_path / "project"
    project.mkdir()
    fake = FakeLLM(ask_file(str(outside)), Reply("ок"))
    run(fake, project)
    assert "секрет" not in fake.calls[1][2]["content"]


def test_sandbox_blocks_symlink_escape(tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("секрет", encoding="utf-8")
    project = tmp_path / "project"
    project.mkdir()
    (project / "link.txt").symlink_to(outside)
    fake = FakeLLM(ask_file("link.txt"), Reply("ок"))
    run(fake, project)
    assert "секрет" not in fake.calls[1][2]["content"]


def test_missing_file_is_reported_to_model_not_raised(tmp_path):
    fake = FakeLLM(ask_file("nope.dsl"), Reply("нет файла"))
    assert run(fake, tmp_path) == "нет файла"
    assert "не найден" in fake.calls[1][2]["content"]


def test_unknown_tool_and_bad_arguments_do_not_crash(tmp_path):
    bad = Reply(None, [
        ToolCall("c1", Function("delete_everything", "{}")),
        ToolCall("c2", Function("read_file", "это не json")),
    ])
    fake = FakeLLM(bad, Reply("пережили"))
    assert run(fake, tmp_path) == "пережили"
    results = [m["content"] for m in fake.calls[1] if m["role"] == "tool"]
    assert "неизвестный инструмент" in results[0]
    assert "не найден" in results[1]  # пустой path -> понятная ошибка


def test_step_limit_stops_endless_loop(tmp_path):
    (tmp_path / "a.dsl").write_text("x", encoding="utf-8")
    fake = FakeLLM(*[ask_file("a.dsl") for _ in range(20)])
    result = run(fake, tmp_path, max_steps=3)
    assert "лимит 3 шагов" in result
    assert len(fake.calls) == 3
