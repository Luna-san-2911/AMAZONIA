"""Matched R20 Nemotron experiment on actual Home project-context reads."""
import argparse
from pathlib import Path
from unittest.mock import patch

from amazonia.actions import Actions
from amazonia.chat import _prepare_prompt
from amazonia.core_tools import _context_tools
from amazonia.egin_runtime import EginSession, verified_binary
from amazonia.home import Home
from amazonia.project_memory import observe
from amazonia.project_plan import save_plan
from amazonia.storage import Blocked, Store, write_json

from verify_r14_nemotron import ROUTE

CASES = [
    ("plan", "Read the saved cedar project plan. Reply only with the ready task ID.", "moss",
     {"scope": "brief", "project": "cedar", "query": "plan"}),
    ("recall", "Read the execution stage of cedar's project brief for exact scope job:trial. "
     "Reply only with its source identifier.", "receipt-cedar-806",
     {"scope": "brief", "project": "cedar", "query": "stage:execution/job:trial"}),
    ("focus", "Call read_context to check the active project before answering. Reply only with its project ID.", "cedar",
     {"scope": "active_project"}),
]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if not Path(_prepare_prompt.__code__.co_filename).resolve().is_relative_to(
            Path(__file__).resolve().parents[1]):
        raise RuntimeError("Use the editable environment for this checkout")
    output = args.output.resolve()
    output.mkdir(exist_ok=False)
    home = Home(output / "state", output / "vault")
    installed = Store(Path.home() / ".amazonia")
    verified_binary(installed)
    home.store.put("runtime", "egin", installed.get("runtime", "egin"))
    observe(home.vault, "cedar", "receipt-cedar-806", "campaign", "job:trial", "observed")
    save_plan(Actions(home), "cedar", {"tasks": [{"id": "moss", "objective": "Inspect notes"}]}, expected=0)
    rows = []
    for index, (name, user, expected, arguments) in enumerate(CASES):
        order = ("baseline", "hint") if index % 2 == 0 else ("hint", "baseline")
        for arm in order:
            session = f"r20-{name}-{arm}"
            home.store.put("session_focus", session, {"project": "cedar"})
            # Since R38 P3.3 the guidance is in the Home system prompt, chosen by model family:
            # the baseline arm gets REPORTING_GUIDANCE plus the generic profile, the hint arm the
            # Nemotron profile. See docs/R20.md for how this differs from the R20 receipt.
            if arm == "baseline":
                with patch("amazonia.model_profiles.family_of", return_value="generic"):
                    agent = EginSession(home.store, session, ROUTE, "", [_context_tools(home, session)[0]])
            else:
                agent = EginSession(home.store, session, ROUTE, "", [_context_tools(home, session)[0]])
            prompt, *_ = _prepare_prompt(home, agent, session, user)
            status, answer = "returned", ""
            try:
                answer = agent.turn(prompt, timeout=90, max_steps=2)["text"].strip()
            except (Blocked, OSError) as error:
                status = type(error).__name__
            state = home.store.get("egin_sessions", session, {})
            calls = [event.get("args") for event in state.get("events", [])
                     if event.get("type") == "tool_call"]
            matches = (len(calls) == 1 and isinstance(calls[0], dict)
                       and all(calls[0].get(key) == value for key, value in arguments.items())
                       and all(key in arguments or value in ("", "all")
                               for key, value in calls[0].items()))
            rows.append({"case": name, "arm": arm, "passed": matches and answer == expected,
                         "answer": answer, "expected": expected, "calls": calls,
                         "status": status, "stats": state.get("stats", {})})
            write_json(output / "receipt.json", {"model": ROUTE, "max_steps": 2, "cases": rows})
    for arm in ("baseline", "hint"):
        print(arm, sum(row["passed"] for row in rows if row["arm"] == arm), "/", len(CASES))
    return int(not all(row["passed"] for row in rows if row["arm"] == "hint"))


if __name__ == "__main__":
    raise SystemExit(main())
