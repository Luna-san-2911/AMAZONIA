"""The CI gates that AGENTS.md names reject bad code, not only pass good code.

Each case takes its command from `ci_gates.GATES` through `ci_gates.command`, runs it in a
temporary copy of `scripts/` with a minimal `src/amazonia`, and first runs the same tree
without the defect. A passing good tree shows that the failure comes from the defect.
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
LEAVES = ("storage", "process", "tool_errors", "task_runtime")


def _load_ci_gates():
    spec = importlib.util.spec_from_file_location("ci_gates", ROOT / "scripts" / "ci_gates.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ci_gates = _load_ci_gates()
GATES = {name: arguments for name, arguments, _ in ci_gates.GATES}


def lines(count: int, body: str = "VALUE = 1") -> str:
    """Source of exactly `count` lines."""
    return "".join(f"{body}\n" for _ in range(count))


def tree(root: Path, files: dict[str, str]) -> Path:
    """A minimal repository: the real scripts, the four leaf modules and `files` under src/amazonia."""
    shutil.copytree(ROOT / "scripts", root / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
    package = root / "src" / "amazonia"
    package.mkdir(parents=True)
    for leaf in LEAVES:
        (package / f"{leaf}.py").write_text("", encoding="utf-8")
    for name, source in files.items():
        (package / name).write_text(source, encoding="utf-8")
    return root


def run_gate(root: Path, name: str) -> subprocess.CompletedProcess:
    argv = ci_gates.command(name, GATES[name])
    assert argv is not None, f"gate {name} has no command"
    return subprocess.run(argv, cwd=root, capture_output=True, text=True, timeout=300)


def output(done: subprocess.CompletedProcess) -> str:
    return done.stdout + done.stderr


def test_compileall_gate_rejects_a_syntax_error(tmp_path):
    good = tree(tmp_path / "good", {"broken.py": "def broken():\n    pass\n"})
    bad = tree(tmp_path / "bad", {"broken.py": "def broken(:\n    pass\n"})
    assert run_gate(good, "compileall").returncode == 0
    done = run_gate(bad, "compileall")
    assert done.returncode != 0
    assert "broken.py" in output(done)


@pytest.mark.skipif(ci_gates.ruff_command() is None and not os.environ.get("CI"),
                    reason="ruff is not installed; the gate skips it outside CI as well")
def test_ruff_gate_rejects_an_undefined_name(tmp_path):
    good = tree(tmp_path / "good", {"names.py": "def value():\n    return 1\n"})
    bad = tree(tmp_path / "bad", {"names.py": "def value():\n    return missing_name\n"})
    assert run_gate(good, "ruff").returncode == 0
    done = run_gate(bad, "ruff")
    assert done.returncode != 0
    assert "F821" in output(done) and "names.py" in output(done)


def test_architecture_gate_rejects_an_oversized_module(tmp_path):
    good = tree(tmp_path / "good", {"plain.py": lines(400)})
    bad = tree(tmp_path / "bad", {"plain.py": lines(401)})
    assert run_gate(good, "architecture").returncode == 0
    done = run_gate(bad, "architecture")
    assert done.returncode != 0
    assert "Review module responsibilities: plain (401 lines)" in output(done)


def test_architecture_gate_rejects_an_oversized_function(tmp_path):
    good = tree(tmp_path / "good", {"plain.py": "def big():\n" + lines(164, "    value = 1")})
    bad = tree(tmp_path / "bad", {"plain.py": "def big():\n" + lines(165, "    value = 1")})
    assert run_gate(good, "architecture").returncode == 0
    done = run_gate(bad, "architecture")
    assert done.returncode != 0
    assert "Review function complexity" in output(done) and "'lines': 166" in output(done)


CYCLES = {
    "top_level": (
        {"first.py": "from .second import helper\n\n\ndef entry():\n    return helper()\n"},
        {"second.py": "from .first import entry\n\n\ndef helper():\n    return 1\n"},
    ),
    "one_import_inside_a_function": (
        {"first.py": "from .second import helper\n\n\ndef entry():\n    return helper()\n"},
        {"second.py": "def helper():\n    from .first import entry\n    return entry\n"},
    ),
}


@pytest.mark.parametrize("shape", sorted(CYCLES))
def test_architecture_gate_rejects_an_import_cycle(tmp_path, shape):
    cyclic_first, cyclic_second = CYCLES[shape]
    good_second = {"second.py": "def helper():\n    return 1\n"}
    good = tree(tmp_path / "good", {**cyclic_first, **good_second})
    bad = tree(tmp_path / "bad", {**cyclic_first, **cyclic_second})
    assert run_gate(good, "architecture").returncode == 0
    done = run_gate(bad, "architecture")
    assert done.returncode != 0
    assert "Review dependencies" in output(done) and "'first'" in output(done)
