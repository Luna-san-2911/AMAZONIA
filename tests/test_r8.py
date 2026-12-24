import pytest

from amazonia.coding_checks import matches_failure


@pytest.mark.parametrize("error", [
    "ERROR collecting tests/test_demo.py", "E   ModuleNotFoundError: missing",
    "SyntaxError: invalid syntax", "IndentationError: expected a block",
    "ERROR: file or directory not found: foo", "ImportError: missing",
])
def test_setup_error_is_not_a_regression(error):
    check = {"exit_code": 1, "stdout": "AssertionError: wrong total", "stderr": error}
    assert not matches_failure(check, {"exit_code": 1, "failure_contains": "wrong total"})


def test_review_tracks_both_line_numbers_and_ignores_context():
    from amazonia.patch_review import review_questions
    diff = """diff --git a/count.py b/count.py
--- a/count.py
+++ b/count.py
@@ -8,3 +8,4 @@
 assert stable
-assert count > 0
-if count < limit:
+trace()
+if count <= limit:
+    pass
"""
    report = review_questions(diff)
    assert [(q["kind"], q["side"], q["line"]) for q in report["questions"]] == [
        ("assertion_removed", "base", 9), ("boundary", "candidate", 10)]
    assert all(q["path"] == "count.py" for q in report["questions"])
    assert not report["truncated"]


def test_review_is_bounded_and_resets_at_file_boundary():
    from amazonia.patch_review import review_questions
    header = "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -0,0 +1,30 @@\n"
    result = review_questions(header + "+except Exception:\n" * 30)
    assert result["truncated"] and len(result["questions"]) == 12
    assert result["questions"][0]["kind"] == "broad_exception"
    assert not review_questions(header + "diff --git a/a.md b/a.md\n+except Exception:\n")["questions"]


def test_guidance_is_frozen_with_remote_step(tmp_path):
    from amazonia.skills import code_guidance, freeze_remote_guidance, skill_reference
    from amazonia.storage import Store

    store = Store(tmp_path)
    procedure = skill_reference("github-development", "references/engineering.md")
    local = code_guidance(store, [], "", "Repair totals")
    assert procedure.strip() in local
    step = {"kind": "code", "agent_objective": "Repair totals"}
    assert freeze_remote_guidance(store, "", [step], "")[0]["agent_guidance"] == local
    assert "agent_guidance" not in step


@pytest.mark.parametrize("calls,answer,grade", [
    ([], "C", "wrong_read"), (["clean", "clean"], "C", "wrong_read"),
    (["clean"], "C or A", "format_error"), (["clean"], "B", "wrong_decision"),
    (["clean"], "C", "pass"),
])
def test_engineering_grades(tmp_path, monkeypatch, calls, answer, grade):
    import runpy
    from pathlib import Path
    from amazonia.storage import Store

    evaluate = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                                  "scripts/evaluate_engineering.py"))["evaluate"]

    class Session:
        def __init__(self, store, name, model, guide, tools):
            assert "Plan one observable behavior" in guide
            self.read = tools[0]

        def turn(self, prompt, **kwargs):
            for name in calls:
                assert self.read(name).endswith("C: neither.")
            return {"text": answer}

    monkeypatch.setitem(evaluate.__globals__, "EginSession", Session)
    assert evaluate(Store(tmp_path), "unused", "clean") == grade
