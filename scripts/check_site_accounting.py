"""Reconcile a normalized synthetic-site intent and scheduler inventory."""
import argparse
import json
from pathlib import Path
import re


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", value):
        raise ValueError("Expected a bounded intent or scheduler identifier")
    return value


def reconcile(evidence):
    if not isinstance(evidence, dict) or set(evidence) != {"expected_intents", "observations"}:
        raise ValueError("Expected an intent inventory and accounting observations")
    expected, observations = evidence["expected_intents"], evidence["observations"]
    if not isinstance(expected, list) or not expected or not isinstance(observations, list):
        raise ValueError("Supply a nonempty intent inventory and a list of observations")
    intents = {identifier(intent): [] for intent in expected}
    if len(intents) != len(expected):
        raise ValueError("Duplicate intent in the inventory")
    owners = {}
    for row in observations:
        if not isinstance(row, dict) or set(row) != {"intent", "status", "job"}:
            raise ValueError("Invalid observation")
        intent = identifier(row["intent"])
        if intent not in intents:
            raise ValueError("Accounting contains an unregistered intent")
        status, job = row["status"], row["job"]
        if status in ("terminal", "active"):
            job = identifier(job)
            owners.setdefault(job, set()).add(intent)
        elif status not in ("absent", "uncertain") or job is not None:
            raise ValueError("Invalid accounting status or job")
        intents[intent].append((status, job))

    result = {}
    for intent, rows in intents.items():
        jobs = {job for _, job in rows if job is not None}
        if len(jobs) > 1 or any(len(owners[job]) > 1 for job in jobs):
            outcome = "conflicting_job_mapping"
        elif any(status == "absent" for status, _ in rows) and jobs:
            outcome = "conflicting_accounting"
        elif not rows or any(status in {"active", "uncertain"} for status, _ in rows):
            outcome = "unresolved"
        else:
            outcome = "terminal" if jobs else "absent"
        result[intent] = {"outcome": outcome, "jobs": sorted(jobs)}
    return {"intents": result, "accounting_reconciled": all(
        row["outcome"] in {"terminal", "absent"} for row in result.values())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipt", type=Path)
    args = parser.parse_args()
    try:
        report = reconcile(json.loads(args.receipt.read_text(encoding="utf-8-sig")))
    except (OSError, ValueError) as error:
        parser.exit(1, f"Accounting evidence rejected: {error}\n")
    print(json.dumps(report, indent=2))
    return 0 if report["accounting_reconciled"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
