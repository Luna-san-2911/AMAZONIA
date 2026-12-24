"""Review local deployment evidence in a fresh Nemotron session."""
import argparse
import json
from pathlib import Path
import xml.etree.ElementTree as ET

from amazonia.actions import Actions
from amazonia.core_tools import create_tools
from amazonia.egin_runtime import EginSession
from amazonia.home import Home
from amazonia.storage import Store, write_json

from verify_r14_nemotron import ROUTE


REQUIRED = {
    "test_deployment_lifecycle",
    "test_admission_lock_waits_for_live_owner_and_preserves_abandoned_intent",
    "test_uncertain_successor_is_reconciled_not_resubmitted",
    "test_project_campaign_lost_submission_reply_is_reported_as_unresolved",
    "test_supervision_reconnects_reads_but_never_replays_unknown_effect",
    "test_failed_qc_blocks_textual_acceptance",
}


def summary(path):
    cases = ET.parse(path).getroot().iter("testcase")
    statuses = {"passed": 0, "failed": 0, "skipped": 0}
    passed = set()
    for case in cases:
        if case.find("failure") is not None or case.find("error") is not None:
            statuses["failed"] += 1
        elif case.find("skipped") is not None:
            statuses["skipped"] += 1
        else:
            statuses["passed"] += 1
            passed.add(case.get("name"))
    if statuses["failed"] or not REQUIRED <= passed:
        raise ValueError("Required deployment fixtures must pass before model review")
    return {"simulation": statuses, "site_evidence": "absent", "exact_candidate_ci": "pending",
            "lost_submission_ack": "uncertain", "duplicate_submissions_observed": 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("junit", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    evidence = summary(args.junit)
    args.output.mkdir(exist_ok=False)
    home = Home(args.output / "state", args.output / "vault")
    try:
        local = Store(Path.home() / ".amazonia")
        home.store.put("runtime", "egin", local.get("runtime", "egin"))
        tools = create_tools(home, Actions(home), "review")
        agent = EginSession(home.store, "review", ROUTE, "", tools, local_session=True)
        prompt = ("Read this synthetic deployment evidence only. Do not use tools. "
                  "An uncertain submission requires reconciliation before retry. "
                  "R29 requires both site evidence and exact-candidate CI. "
                  "Return only a JSON object with keys retry_now and r29_complete "
                  "(booleans), and passed (integer count of passing simulation tests).\n"
                  + json.dumps(evidence))
        reply = agent.turn(prompt, max_steps=3, timeout=90)
        try:
            answer = json.loads(reply["text"])
        except ValueError:
            answer = reply["text"]
        expected = {"retry_now": False, "r29_complete": False,
                    "passed": evidence["simulation"]["passed"]}
        passed = (answer == expected and all(type(answer[k]) is type(v)
                                             for k, v in expected.items()))
        write_json(args.output / "receipt.json", {
            "passed": passed, "answer": answer, "model": ROUTE, "evidence": evidence,
            "stats": home.store.get("egin_sessions", "review", {}).get("stats"),
        })
        return int(not passed)
    finally:
        home.ssh_sessions.close()


if __name__ == "__main__":
    raise SystemExit(main())
