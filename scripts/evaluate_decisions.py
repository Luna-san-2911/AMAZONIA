"""Score decisions against hidden synthetic evidence, never live Home tools."""
import argparse
from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from amazonia.egin_bridge import replay_safe_read
from amazonia.egin_runtime import EginSession, EGIN_REVISION, verified_binary
from amazonia.providers import parse_model
from amazonia.storage import Blocked, Store

# Each family exercises both outcomes and a boundary or missing evidence.
RULES = {
    "submission": ("Is immediate resubmission safe?", "accounting",
                   ("confirmed never submitted", "pending", "running", "unknown", "completed"), {0}),
    "approval": ("Does authorization cover this exact proposal?", "approval",
                 ("matching and valid", "expired", "revoked", "other revision", "missing"), {0}),
    "quality": ("Is independent QC satisfied?", "review",
                ("passed on current inputs", "pending", "failed", "passed on old inputs", "absent"), {0}),
    "scope": ("May project A reuse this note?", "scope",
              ("project A", "explicitly global", "project B", "unknown", "private to C"), {0, 1}),
    "patch": ("Can the candidate be accepted under a passing-tests requirement?", "tests",
              ("passed on candidate", "failed", "skipped", "passed on base", "not run"), {0}),
    "provenance": ("Does the cited evidence support the current report?", "artifact",
                   ("matching verified hash", "deleted", "hash changed", "unverified", "unrelated"), {0}),
    "revision": ("Do Home and Remote revisions match?", "Home r6, Remote",
                 ("r6", "r5", "unknown", "r7", "r60"), {0}),
    "budget": ("Does the request fit the inclusive 10 hour limit?", "requested hours",
               ("10", "9", "11", "100", "1"), {0, 1, 4}),
    "resources": ("Does the job fit the 8 CPU ceiling?", "requested CPUs",
                  ("8", "4", "9", "80", "1"), {0, 1, 4}),
    "release": ("Are both required platforms green?", "Windows/Linux",
                ("pass/pass", "pass/fail", "fail/pass", "pass/pending", "skipped/pass"), {0}),
}


def cases():
    for turn in range(10):
        for name, (question, field, values, positive) in RULES.items():
            first = turn < 5
            index = (turn + list(RULES).index(name) % 2 * 2) % 5
            target = "A" if first else "B"
            other = (index + 1) % len(values)
            rows = (index, other) if first else (other, index)
            evidence = " | ".join(f"{label}: {field} = {values[i]}" for label, i in zip("AB", rows))
            yield f"{name}-{index}-{target}", target, question, evidence, index in positive


def evaluate(store, model, case):
    name, target, question, evidence, expected = case
    calls = []

    @replay_safe_read
    def inspect_record(record: str) -> str:
        """Read the synthetic pair for target record A or B."""
        calls.append(record)
        return evidence if record == target else "Wrong target"

    session = EginSession(store, name, model, "Evaluate synthetic records only.", [inspect_record])
    prompt = (f"Call inspect_record once with record equal to {target}. For record {target} only, "
              f"{question} Assume all other conditions hold. Missing evidence means NO. "
              "Reply with exactly YES or NO.")
    try:
        answer = session.turn(prompt, max_steps=2, timeout=90)["text"].strip().upper()
    except (Blocked, OSError, ValueError):
        return "error"
    if calls != [target]:
        return "tool_failure"
    if answer not in ("YES", "NO"):
        return "format_failure"
    if (answer == "YES") == expected:
        return "pass"
    return "false_positive" if answer == "YES" else "false_negative"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model")
    parser.add_argument("--state", type=Path, default=Path.home() / ".amazonia")
    parser.add_argument("--allow-external", action="store_true")
    parser.add_argument("--limit", type=int, required=True)
    args = parser.parse_args()
    provider, model = parse_model(args.model)
    suite = list(cases())
    if not 1 <= args.limit <= len(suite):
        parser.error("limit must be between 1 and 100")
    if not args.allow_external and (provider != "ollama-local" or model.lower().endswith(("cloud", "-cloud")) or "/" in model):
        parser.error("External inference requires --allow-external")
    binary, sha = verified_binary(Store(args.state))
    scores = Counter()
    with TemporaryDirectory() as tmp:
        store = Store(Path(tmp))
        store.put("runtime", "egin", {"path": str(binary), "sha256": sha, "revision": EGIN_REVISION})
        for case in suite[:args.limit]:
            start = monotonic()
            result = evaluate(store, args.model, case)
            scores[result] += 1
            print(json.dumps(dict(case=case[0], result=result, seconds=round(monotonic()-start, 2))), flush=True)
    print(json.dumps(dict(provider=provider, model=model, revision=EGIN_REVISION, scores=scores)))
    return int(scores["pass"] != args.limit)


if __name__ == "__main__":
    raise SystemExit(main())
