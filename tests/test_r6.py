import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import evaluate_decisions as runner
sys.path.pop(0)


def test_decision_coverage():
    cases = list(runner.cases())
    assert len({case[0] for case in cases}) == len(cases) == 100
    for family in runner.RULES:
        rows = [case for case in cases if case[0].startswith(family + "-")]
        assert {(row[1], row[-1]) for row in rows} == {
            ("A", True), ("B", True), ("A", False), ("B", False)}


@pytest.mark.parametrize("calls,answer,status", [
    ([], "YES", "tool_failure"), (["B"], "YES", "tool_failure"),
    (["A", "A"], "YES", "tool_failure"), (["A"], "YES or NO", "format_failure"),
    (["A"], "NO", "false_negative"), (["A"], "YES", "pass"),
])
def test_grade(monkeypatch, calls, answer, status):
    class Session:
        def __init__(self, store, name, model, instructions, tools):
            self.read = tools[0]

        def turn(self, prompt, **kwargs):
            for record in calls:
                self.read(record)
            return {"text": answer}

    monkeypatch.setattr(runner, "EginSession", Session)
    assert runner.evaluate(None, "unused", next(runner.cases())) == status


def test_consent_before_runtime(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["eval", "openai:demo", "--limit", "1"])
    with pytest.raises(SystemExit):
        runner.main()
    assert "--allow-external" in capsys.readouterr().err

def test_import_audit(tmp_path):
    import runpy
    audit = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/audit_dependencies.py"))
    (tmp_path / "a.py").write_text("from .b import x\nimport amazonia.c\n")
    (tmp_path / "b.py").write_text("from . import c\n")
    (tmp_path / "c.py").write_text("def lazy():\n    import amazonia.a\n")
    assert audit["dependencies"](tmp_path) == {"a": {"b", "c"}, "b": {"c"}, "c": set()}
