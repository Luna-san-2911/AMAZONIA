"""The release check's required names must exist in the CI workflow file."""
import re
from pathlib import Path
import runpy

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
REQUIRED = runpy.run_path(str(ROOT / "scripts/check_release_ci.py"))["REQUIRED"]
MATRIX_LABEL = re.compile(r"^(?P<job>[\w-]+) \((?P<os>[\w.-]+)\)$")


def _names_a_job(label):
    """A matrix label such as 'distribution (ubuntu-latest)' names job 'distribution' over that OS."""
    match = MATRIX_LABEL.match(label)
    if match is None:
        return re.search(rf"^  {re.escape(label)}:\s*$", WORKFLOW, re.M) is not None
    return (re.search(rf"^  {re.escape(match['job'])}:\s*$", WORKFLOW, re.M) is not None
            and re.search(rf"^\s*os: \[.*\b{re.escape(match['os'])}\b", WORKFLOW, re.M) is not None)


def _names_a_step(label):
    return re.search(rf"^\s*(- )?name: {re.escape(label)}\s*$", WORKFLOW, re.M) is not None


def test_every_required_job_exists_in_the_workflow():
    missing = [job for job in REQUIRED if not _names_a_job(job)]
    assert not missing, f"Jobs named by check_release_ci.py are not in ci.yml: {missing}"


def test_every_required_step_exists_in_the_workflow():
    steps = {step for group in REQUIRED.values() for step in group}
    missing = sorted(step for step in steps if not _names_a_step(step))
    assert not missing, f"Steps named by check_release_ci.py are not in ci.yml: {missing}"
