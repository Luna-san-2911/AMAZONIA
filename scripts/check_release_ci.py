"""Check exported Python CI metadata against a specific release candidate."""
import argparse
import json
from pathlib import Path
import re

RECOVERY = "Recover R23 records and rehearse rollback with native Egin"
NATIVE = "Real Egin binary with local mock model and MCP boundary"
HOME_MIGRATION = "Verify native Home checkpoint migration and ACP approvals"
PACKAGE = "Build and verify the complete packaged definition"
REQUIRED = {
    "python": ("Run fast regression and simulated SLURM tests", "Verify package and CLI"),
    "distribution (ubuntu-latest)": (PACKAGE,),
    "distribution (windows-latest)": (PACKAGE,),
    "integrations": ("Verify complete Home installer and real offline sandbox", "Verify idempotent Home upgrade",
                     NATIVE, HOME_MIGRATION, RECOVERY,
                     "Verify real PR 33 and R37 wheel upgrades and the simulated deployment"),
    "windows-install": ("Verify complete Windows Home installer",
                        "Real native Egin binary with local mock model and MCP boundary", HOME_MIGRATION, RECOVERY,
                        "Verify optional managed Windows clients"),
}


def check(candidate, run):
    if not re.fullmatch(r"[0-9a-f]{40}", candidate):
        raise ValueError("Supply the full lowercase candidate commit SHA")
    if run.get("headSha") != candidate:
        raise ValueError("CI head SHA differs from the candidate")
    if (run.get("workflowName"), run.get("event"), run.get("status"), run.get("conclusion")) != (
            "Python CI", "workflow_dispatch", "completed", "success"):
        raise ValueError("Require a successful manually dispatched Python CI run")

    def collect(rows):
        found = {}
        for row in rows:
            name = row["name"]
            if name in found:
                raise ValueError(f"Ambiguous duplicate CI entry {name}")
            found[name] = row
        return found

    def require_success(row, label):
        if row.get("status") != "completed" or row.get("conclusion") != "success":
            raise ValueError(f"Required CI entry did not succeed: {label}")

    jobs = collect(run["jobs"])
    for name, required_steps in REQUIRED.items():
        job = jobs.get(name, {})
        require_success(job, name)
        steps = collect(job["steps"])
        for step in required_steps:
            require_success(steps.get(step, {}), f"{name} / {step}")
    return {"candidate": candidate, "required_jobs": list(REQUIRED), "metadata": "passed",
            "remaining_review": "Verify run provenance and inspect pytest skip reasons in job logs"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate")
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    try:
        report = check(args.candidate, json.loads(args.run.read_text(encoding="utf-8-sig")))
    except (ValueError, KeyError, TypeError, AttributeError, OSError) as error:
        parser.exit(1, f"Release evidence rejected: {error}\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
