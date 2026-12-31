"""Run every CI gate in order: the one list CI and the local suite both use.

    python scripts/ci_gates.py

Stops at the first failing gate and names it with the command that fixes it. To add a
gate, add one line to GATES.
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUFF_ARGS = ["check", "src/amazonia", "--select", "E4,E7,E9,F821,F822,F823", "--output-format", "concise"]

# (name, command after the interpreter, what to do when it fails)
GATES = (
    ("compileall", ["-m", "compileall", "-q", "src/amazonia"], "fix the syntax error it names"),
    ("architecture", ["scripts/architecture_check.py", "--check"],
     "split the module or function it names (modules <= 400 lines, functions within the limits)"),
    ("ruff", None, "fix the undefined name, bad import or syntax problem it names"),
    ("history", ["scripts/history_check.py"],
     "rewrite the comment or docstring it names to say what is true now"),
    ("digest-literals", ["scripts/check_digest_literals.py"],
     "import HOME_SPECS_SHA256 from tests/specs_digest.py"),
    ("actions-docs", ["-m", "amazonia.action_registry", "--check"],
     "run python -m amazonia.action_registry --write-docs"),
    ("skills", ["scripts/check_skills.py"], "fix the skill catalog error it names"),
    ("shims", ["scripts/check_shims.py"], "import from the defining module and patch where it is used"),
    ("freeze-definition", ["scripts/freeze_definition.py", "--check"],
     "run python scripts/freeze_definition.py on the base revision, then add its migration row"),
    ("specs-digest", ["scripts/update_specs_digest.py", "--check"], "run python scripts/update_specs_digest.py"),
)


def ruff_command():
    found = shutil.which("ruff") or str(Path(sys.executable).with_name("ruff"))
    return [found, *RUFF_ARGS] if Path(found).exists() else None


def command(name, arguments):
    if name == "ruff":
        return ruff_command()
    return [sys.executable, *arguments]


def run(gates=GATES, root=ROOT, out=sys.stdout):
    """Run each gate; return the name of the first failing one, or None."""
    for name, arguments, fix in gates:
        argv = command(name, arguments)
        if argv is None:
            if os.environ.get("CI"):
                print(f"gate {name}: FAIL (ruff is not installed): pip install ruff==0.14.9", file=out)
                return name
            print(f"gate {name}: skipped (ruff is not installed)", file=out)
            continue
        done = subprocess.run(argv, cwd=root, capture_output=True, text=True, timeout=300)
        if done.returncode:
            print(f"gate {name}: FAIL\n{(done.stderr or done.stdout)[-3000:]}\nfix: {fix}", file=out)
            return name
        print(f"gate {name}: ok", file=out)
    return None


def main():
    return 1 if run() else 0


if __name__ == "__main__":
    sys.exit(main())
