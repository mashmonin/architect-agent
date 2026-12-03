"""Сравнение двух версий детектора (spec 008, задача 2). Значения в выводе не появляются."""
import importlib.util
import types
from pathlib import Path

from architect.core import gateway
from architect.core.gateway import Match

SPEC = importlib.util.spec_from_file_location("secret_diff", Path(__file__).resolve().parents[1] / "scripts" / "secret_diff.py")
secret_diff = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(secret_diff)

VALUE = "Zq9CanaryValue"


def detector(spans):
    """Подставной «старый» детектор: находит заданные куски текста."""
    def find(text, categories, dsl=False, code=False):
        return [Match("SECRET", text.index(s), text.index(s) + len(s)) for s in spans if s in text]
    return types.SimpleNamespace(find=find, is_code_file=gateway.is_code_file)


def test_changes_are_classified_by_line_and_never_show_values(tmp_path):
    (tmp_path / "a.env").write_text(f"password={VALUE}\nplain=gone-marker\ntoken={VALUE}x\nother=1\n", encoding="utf-8")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "b.env").write_text(f"password={VALUE}\n", encoding="utf-8")
    old = detector(["gone-marker", VALUE[:5], f"{VALUE}x"[1:]])        # начало значения в строке 1, хвост в строке 3
    totals, changes = secret_diff.compare(tmp_path, old, detector([VALUE, f"{VALUE}x"]))
    assert totals["files"] == 1                                        # зависимости не сравниваются, как в scan
    assert changes == [("a.env", 1, "другие границы"), ("a.env", 2, "пропала"), ("a.env", 3, "другие границы")]
    text = secret_diff.report(tmp_path, totals, changes, show_list=True)
    assert VALUE not in text and "gone-marker" not in text


def test_new_finding_is_reported(tmp_path):
    (tmp_path / "a.env").write_text(f"x={VALUE}\n", encoding="utf-8")
    totals, changes = secret_diff.compare(tmp_path, detector([]), detector([VALUE]))
    assert changes == [("a.env", 1, "новая")] and totals["old"] == 0 and totals["new"] == 1


def test_base_detector_is_loaded_from_git():
    old = secret_diff.load_detector(secret_diff.BASE)
    assert old is not gateway and [m.kind for m in old.find("password=abc123", {"secrets"})] == ["SECRET"]
