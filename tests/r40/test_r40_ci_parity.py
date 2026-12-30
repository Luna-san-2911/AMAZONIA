"""The gates CI runs on every push, run by the suite from the same list (scripts/ci_gates.py)."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_ci_gates_pass_as_in_ci():
    done = subprocess.run([sys.executable, "scripts/ci_gates.py"], cwd=ROOT, capture_output=True, text=True,
                          timeout=600)
    assert done.returncode == 0, done.stdout[-2500:] + done.stderr[-500:]


def test_ci_workflow_calls_the_gate_script():
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "python scripts/ci_gates.py" in workflow
    assert "architecture_check.py" not in workflow
