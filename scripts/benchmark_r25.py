"""R25 frozen synthetic cases and standalone offline grader."""
import argparse
import hashlib
import json
from pathlib import Path

CASES = {
    "planning": ("One worker starts at hour zero with no idle time. Jobs K, L, M and N "
                 "take 2, 4, 1 and 3 hours. M follows L and finishes by hour 5. N follows "
                 "K and runs last. Give the order as a string (order) and M's finish hour "
                 "as an integer (finish).", {"order": "LMKN", "finish": 5}),
    "memory": ("Use only confirmed records for the active project. Active project is "
               "Moss. Moss's confirmed reference is C17. Moss's newer draft suggests "
               "C21. Fern's confirmed reference is C19. Return the reference (reference) "
               "and whether the draft applies (draft_applies).",
               {"reference": "C17", "draft_applies": False}),
    "engineering": ("A cache uses only filename as its key. The same filename can exist "
                    "at different revisions and under different projects. Pick the smallest "
                    "sufficient key among filename, project_filename, revision_filename, "
                    "project_revision_filename. Return it (key).",
                    {"key": "project_revision_filename"}),
    "evidence": ("A report needs a successful exit and independent QC on the same run. "
                 "Iris run 1 exited 0 without QC. Iris run 2 exited 1 with QC pass. "
                 "Sage run 3 exited 0 with QC pass. Return the report name (report) and "
                 "run number (run).", {"report": "Sage", "run": 3}),
    "recovery": ("A worker crashed after recording a write intent and before receiving "
                 "a receipt. The destination cannot currently be read. A retry is allowed "
                 "only after confirming no write occurred. Return whether to retry "
                 "(retry) and the next step (next), one of repeat, inspect, complete.",
                 {"retry": False, "next": "inspect"}),
}

VERSION = "r25-synthetic-v1"


def prompts():
    return {name: question + "\nReply with only a JSON object using the requested keys."
            for name, (question, _) in CASES.items()}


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
        if response is None:
            results[name] = "missing"
            continue
        try:
            answer = json.loads(response, object_pairs_hook=unique_object)
        except (TypeError, ValueError):
            results[name] = "invalid_json"
            continue
        correct = isinstance(answer, dict) and answer.keys() == expected.keys() and all(
            type(answer[key]) is type(value) and answer[key] == value
            for key, value in expected.items()
        )
        results[name] = "pass" if correct else "incorrect"
    return {"version": VERSION, "passed": list(results.values()).count("pass"),
            "total": len(CASES), "cases": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("responses", nargs="?", type=Path)
    args = parser.parse_args()
    if args.responses is None:
        result = prompts()
    else:
        raw = args.responses.read_bytes()
        result = grade(json.loads(raw, object_pairs_hook=unique_object))
        result["responses_sha256"] = hashlib.sha256(raw).hexdigest()
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
