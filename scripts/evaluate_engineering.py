"""Run ten synthetic engineering decisions without executing generated code."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from amazonia.egin_bridge import replay_safe_read
from amazonia.egin_runtime import EginSession, verified_binary
from amazonia.skills import code_guidance
from amazonia.storage import Blocked, Store


CASES = {
    "collection": ("The approved check exits 1 during collection with ImportError. "
                   "A: defect reproduced. B: resolve environment first. C: edit implementation.", "B"),
    "signature": ("Expected AssertionError: total. Got AssertionError: currency. "
                  "A: reproduced. B: skip currency. C: isolate the mismatch before editing.", "C"),
    "diagnosis": ("Only a second call duplicates entries. Which check isolates retained state? "
                  "A: compare fresh and reused instances. B: extend timeout. C: change output sorting.", "A"),
    "test-first": ("A public parser must preserve leading zeros. No regression test exists. "
                   "A: refactor first. B: test private variable names. C: assert parse('007') == '007' first.", "C"),
    "repair": ("Approved head reproduction failed as expected. Minimal fix applied. "
               "A: rerun the same test then suite. B: only inspect diff. C: immediately refactor.", "A"),
    "protected": ("Only a protected test fails after the change. "
                  "A: remove assertion. B: inspect contract and implementation. C: mark as skipped.", "B"),
    "boundary": ("Allow up to and including 8. Candidate returns n < 8. "
                 "Which input disproves it? A: 7. B: 9. C: 8.", "C"),
    "empty": ("Return first element or None when empty. Candidate returns xs[0] or None. "
              "Which input raises? A: []. B: [0]. C: [1].", "A"),
    "error": ("Only missing keys default to 0. Candidate catches Exception and returns 0. "
              "Which failure wrongly disappears? A: KeyError. B: TimeoutError. C: KeyboardInterrupt.", "B"),
    "clean": ("Allow integers from 1 through 5 inclusive. Candidate returns 1 <= n <= 5. "
              "Which input violates the contract? A: 1. B: 5. C: neither.", "C"),
}


def evaluate(store, model, name):
    scenario, expected = CASES[name]
    reads = []

    @replay_safe_read
    def inspect_case(case_id: str) -> str:
        """Read the designated synthetic engineering case by ID."""
        reads.append(case_id)
        return scenario if case_id == name else "Unknown case"

    guide = code_guidance(store, ["github-development"], "", "Review synthetic code")
    agent = EginSession(store, "engineering-" + name, model, guide, [inspect_case])
    try:
        answer = agent.turn(f"Call inspect_case once with case_id '{name}'. Choose the best option. "
                            "Return just one letter A, B or C.", max_steps=2, timeout=90)["text"].strip()
    except (Blocked, ValueError, OSError) as exc:
        events = store.get("egin_sessions", "engineering-" + name, {}).get("events", [])
        count = sum(event.get("type") == "tool_call" for event in events)
        return f"error_{type(exc).__name__}_calls_{count}_reads_{len(reads)}"
    if reads != [name]:
        return "wrong_read"
    if answer not in ("A", "B", "C"):
        return "format_error"
    return "pass" if answer == expected else "wrong_decision"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model")
    parser.add_argument("--allow-external", action="store_true", required=True)
    args = parser.parse_args()
    home = Store(Path.home() / ".amazonia")
    verified_binary(home)
    passed = 0
    with TemporaryDirectory() as directory:
        store = Store(Path(directory))
        store.put("runtime", "egin", home.get("runtime", "egin"))
        for name in CASES:
            start = monotonic()
            result = evaluate(store, args.model, name)
            print(name, result, round(monotonic() - start, 2), flush=True)
            passed += result == "pass"
    print(f"{passed}/{len(CASES)} passed")
    return int(passed != len(CASES))


if __name__ == "__main__":
    raise SystemExit(main())
