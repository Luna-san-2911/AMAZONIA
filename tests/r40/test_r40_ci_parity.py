"""The structural and lint gates CI runs on every push, so the local suite fails the same way."""
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _ruff():
    found = shutil.which("ruff") or str(Path(sys.executable).with_name("ruff"))
    return found if Path(found).exists() else None


def test_architecture_check_passes_as_in_ci():
    done = subprocess.run([sys.executable, "scripts/architecture_check.py", "--check"], cwd=ROOT,
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:] or done.stdout[-500:]


def test_ruff_passes_as_in_ci():
    ruff = _ruff()
    if ruff is None:
        pytest.skip("ruff is not installed")
    done = subprocess.run([ruff, "check", "src/amazonia", "--select", "E4,E7,E9,F821,F822,F823",
                           "--output-format", "concise"], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout[-2000:]
