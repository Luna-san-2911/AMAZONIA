"""Standalone benchmark fixture and grader. Uses only the standard library."""
import argparse
import hashlib
import json
from pathlib import Path

VERSION = "r14-synthetic-v1"
CASES = {
    "planning": (
        "Only one job can run at a time. Jobs A, B, C, D take 4, 2, 3, 1 hours. "
        "C requires A and D requires B. C must finish by hour 7 and D by hour 10. "
        "Start at hour zero with no idle time. B must run before D and D must run last. Return job order as a string and "
        "C's finish hour as an integer.",
        {"order": "ACBD", "c_finish": 7},
    ),
    "evidence": (
        "Acceptance requires exit code 0 and an independent QC pass on the same attempt. "
        "Atlas attempt 1 has exit 1 and QC pass; attempt 2 has exit 0 and QC pending. "
        "Birch attempt 1 has exit 0 and QC pass. Cedar attempt 1 has exit 0 and QC fail. "
        "Return the accepted artifact name and whether Atlas can be accepted now.",
        {"accepted": "Birch", "atlas_accepted": False},
    ),
    "debugging": (
        "A function grants access when active OR (admin AND verified). The policy "
        "requires active AND (admin OR verified). Consider these records in order, "
        "listed as (active, admin, verified): A=(0,1,1), B=(1,0,0), "
        "C=(1,0,1), D=(1,1,0), E=(0,0,1). Return a string of the records "
        "incorrectly granted access, in input order, and their integer count.",
        {"false_grants": "AB", "count": 2},
    ),
    "reconciliation": (
        "A former worker saved an intent to submit job Quartz but lost its response. "
        "There is no local job ID and the scheduler lookup for that intent timed out. "
        "The policy permits retry only after a definitive absence result. "
        "Return whether retry is allowed now and the next operation, chosen "
        "from submit, reconcile, or close.",
        {"retry": False, "next": "reconcile"},
    ),
}


def prompts():
    return {
        name: question + "\nReply with only a JSON object using these exact keys: "
        + ", ".join(expected) + "."
        for name, (question, expected) in CASES.items()
    }


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def grade(responses):
    if not isinstance(responses, dict) or responses.keys() - CASES.keys():
        raise ValueError("Unexpected response file or case IDs")
    results = {}
    for name, (_, expected) in CASES.items():
        response = responses.get(name)
        try:
            answer = json.loads(response, object_pairs_hook=unique_object)
        except (TypeError, ValueError):
            results[name] = "missing" if response is None else "invalid_json"
            continue
        passed = isinstance(answer, dict) and answer.keys() == expected.keys() and all(
            type(answer[key]) is type(value) and answer[key] == value
            for key, value in expected.items()
        )
        results[name] = "pass" if passed else "incorrect"
    return {"version": VERSION, "passed": list(results.values()).count("pass"),
            "total": len(CASES), "cases": results}


def main():
    parser = argparse.ArgumentParser(
        description="Standalone R14 benchmark fixture and grader. Uses only the standard library.")
    parser.add_argument("responses", type=Path, nargs="?")
    args = parser.parse_args()
    if args.responses is None:
        print(json.dumps(prompts(), indent=2))
    else:
        raw = args.responses.read_bytes()
        result = grade(json.loads(raw, object_pairs_hook=unique_object))
        result["responses_sha256"] = hashlib.sha256(raw).hexdigest()
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
