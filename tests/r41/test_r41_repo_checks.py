"""The repo checks (history, digest literals, specs digest fixture, gate list) fail on the mistakes they exist for."""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

import specs_digest

ROOT = Path(__file__).resolve().parents[2]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


history = load("history_check")
literals = load("check_digest_literals")
updater = load("update_specs_digest")
gates = load("ci_gates")

# The comment commit f81e643 added to context_compaction.py; the history check exists to refuse it.
TIER_COMMENT = ("# Tier 1 (R40 P3): above TIER1 of the budget, tool results older than the last KEEP exchanges of the\n"
                "# current chain become stubs; it runs only when that frees FREE of the budget.\n")


@pytest.fixture
def tree(tmp_path):
    """A tmp repo root holding a copy of context_compaction.py."""
    target = tmp_path / "src" / "amazonia"
    target.mkdir(parents=True)
    (target / "context_compaction.py").write_text(
        (ROOT / "src" / "amazonia" / "context_compaction.py").read_text(encoding="utf-8"), encoding="utf-8")
    for top in ("tests", "scripts"):
        (tmp_path / top).mkdir()
    return tmp_path


def run(tree, *argv):
    return history.main(list(argv), root=tree)


def test_history_check_fails_on_the_replayed_phase_comment(tree, capsys):
    module = tree / "src" / "amazonia" / "context_compaction.py"
    assert run(tree) == 0
    module.write_text(module.read_text(encoding="utf-8") + "\n" + TIER_COMMENT, encoding="utf-8")
    assert run(tree) == 1
    message = capsys.readouterr().err
    assert "src/amazonia/context_compaction.py" in message and "'R40'" in message
    assert "say what is true now; history goes to git or docs/" in message


def test_history_check_fails_on_a_docstring_label(tree, capsys):
    module = tree / "src" / "amazonia" / "context_compaction.py"
    module.write_text(module.read_text(encoding="utf-8")
                      + '\n\ndef added():\n    """Trims results (R40 D1)."""\n', encoding="utf-8")
    assert run(tree) == 1
    assert "'R40'" in capsys.readouterr().err


@pytest.mark.parametrize("comment", ["# the previous release kept this", "# measured on 3 runs", "# owner decision: skip",
                                     "# changed on 2026-12-30", "# see P3.5", "# fixed in F1.5",
                                     "# dogfood spent the cap", "# the approved action (wave 2)", "# every phase 1 task"])
def test_history_check_patterns(tree, comment):
    (tree / "tests" / "test_new.py").write_text(comment + "\n", encoding="utf-8")
    assert run(tree) == 1


def test_history_check_ignores_data_strings_and_lowercase_words(tree):
    (tree / "tests" / "test_data.py").write_text(
        'NAME = "R39 migration row"\nTEXT = """R40 in a string"""\n# r2 ratio and a P3 label alone\n', encoding="utf-8")
    assert run(tree) == 0


def test_a_file_the_baseline_once_allowed_fails(tree, capsys):
    module = tree / "src" / "amazonia" / "context_compaction.py"
    (tree / "tests" / "fixtures").mkdir()
    (tree / "tests" / "fixtures" / "history_baseline.json").write_text(
        json.dumps({"src/amazonia/context_compaction.py": 5}), encoding="utf-8")
    original = module.read_text(encoding="utf-8")
    module.write_text(original + "\n" + TIER_COMMENT, encoding="utf-8")
    expected = len((original + "\n").splitlines()) + 1
    assert run(tree) == 1
    assert f"src/amazonia/context_compaction.py:{expected}: 'R40'" in capsys.readouterr().err


def test_there_is_no_option_that_accepts_history(tree):
    for option in ("--update", "--strict"):
        with pytest.raises(SystemExit) as stopped:
            run(tree, option)
        assert stopped.value.code == 2
    assert not (ROOT / "tests" / "fixtures" / "history_baseline.json").exists()


def test_unreadable_python_is_reported(tree, capsys):
    (tree / "scripts" / "broken.py").write_text("def broken(:\n", encoding="utf-8")
    assert run(tree) == 1
    assert "scripts/broken.py:1: 'unreadable Python'" in capsys.readouterr().err


def test_the_gate_script_runs_the_strict_check(tree, capsys):
    import io
    (tree / "scripts" / "history_check.py").write_text(
        (ROOT / "scripts" / "history_check.py").read_text(encoding="utf-8"), encoding="utf-8")
    (tree / "tests" / "test_new.py").write_text("# R9 label\n", encoding="utf-8")
    history_gate = [gate for gate in gates.GATES if gate[0] == "history"]
    out = io.StringIO()
    assert gates.run(history_gate, root=tree, out=out) == "history"
    assert "tests/test_new.py:1" in out.getvalue()


def test_repo_has_no_history():
    assert history.scan(ROOT) == {}


def digest_tree(tmp_path, content):
    fixture = tmp_path / "tests" / "fixtures" / "home_specs_digest.json"
    fixture.parent.mkdir(parents=True)
    fixture.write_text(json.dumps({"home_specs_sha256": "ab" * 32}), encoding="utf-8")
    (tmp_path / "scripts").mkdir()
    (tmp_path / "tests" / "r38").mkdir()
    (tmp_path / "tests" / "r38" / "test_new_action.py").write_text(content, encoding="utf-8")
    return fixture


def test_digest_literal_check_fails_on_a_pinned_copy(tmp_path, capsys):
    """A test file that pins the digest again, the shape of the commit that added literature_search_plan."""
    fixture = digest_tree(tmp_path, f'HOME_SPECS_SHA256 = "{"ab" * 32}"\n')
    assert literals.main(root=tmp_path, fixture=fixture) == 1
    message = capsys.readouterr().err
    assert "tests/r38/test_new_action.py:1" in message and "tests/specs_digest.py" in message


def test_digest_literal_check_passes_without_a_copy(tmp_path):
    fixture = digest_tree(tmp_path, "from specs_digest import HOME_SPECS_SHA256\n")
    assert literals.main(root=tmp_path, fixture=fixture) == 0


def test_no_digest_literal_in_the_repo():
    assert literals.find() == []


def test_specs_digest_fixture_matches_the_code():
    assert specs_digest.HOME_SPECS_SHA256 == updater.compute()


def test_specs_digest_check_fails_when_a_capability_docstring_changes(tmp_path, monkeypatch, capsys):
    fixture = tmp_path / "home_specs_digest.json"
    fixture.write_text(json.dumps({"home_specs_sha256": specs_digest.HOME_SPECS_SHA256}), encoding="utf-8")
    assert updater.main(["--check"], fixture=fixture) == 0
    from amazonia import core_tools, home_migration
    # The recorded definition has no frozen copy yet, whatever the table holds today.
    monkeypatch.setattr(home_migration, "DEFINITIONS", tuple(
        row for row in home_migration.DEFINITIONS if row.specs[1] != specs_digest.HOME_SPECS_SHA256))
    real = core_tools.create_tools

    def changed(*args, **kwargs):
        tools = real(*args, **kwargs)
        tools[0].__doc__ = (tools[0].__doc__ or "") + " A new sentence."
        return tools

    monkeypatch.setattr(core_tools, "create_tools", changed)
    assert updater.main(["--check"], fixture=fixture) == 1
    assert "run python scripts/update_specs_digest.py" in capsys.readouterr().err
    assert updater.main([], fixture=fixture) == 1
    assert "python scripts/freeze_definition.py" in capsys.readouterr().err
    assert updater.recorded(fixture) == specs_digest.HOME_SPECS_SHA256


def test_gate_runner_stops_at_the_first_failure_and_names_the_fix(tmp_path):
    import io
    out = io.StringIO()
    failing = (("first", ["-c", "print('ran')"], "n/a"),
               ("second", ["-c", "raise SystemExit(3)"], "do the second thing"),
               ("third", ["-c", "print('never')"], "n/a"))
    assert gates.run(failing, root=tmp_path, out=out) == "second"
    text = out.getvalue()
    assert "gate first: ok" in text and "gate second: FAIL" in text and "fix: do the second thing" in text
    assert "third" not in text


def test_gate_list_names_every_ci_gate():
    names = [name for name, _, _ in gates.GATES]
    assert names == ["compileall", "architecture", "ruff", "history", "digest-literals", "actions-docs",
                     "skills", "shims", "freeze-definition", "specs-digest"]
