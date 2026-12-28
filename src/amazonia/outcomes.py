"""Evidence for the approved objective, separate from delivery of an action result."""
import re
import time

from .storage import digest


def record(domain, checks, *, failure=None, next_step=None):
    items = [{"criterion": name, "expected": expected, "observed": actual,
              "passed": actual is not None and type(expected) is type(actual) and expected == actual}
             for name, expected, actual in checks]
    missing = [item["criterion"] for item in items if not item["passed"]]
    status = "failed" if failure else "verified" if items and not missing else "unverified"
    return {"domain": domain, "status": status, "checks": items, "observed_at": time.time(),
            "failure": failure, "next_step": None if status == "verified" else next_step or
            "Collect independent evidence for " + (", ".join(missing) or domain)}


def ssh_record(row):
    hosts = row.get("hosts", [])
    return record("ssh", [
        ("authenticated identity", True, row.get("last_verified_stage") in {"remote_user", "remote_readiness"}),
        ("pinned RPC", True, bool(hosts) and all(bool(h.get("expected_revision")) and
          h["expected_revision"] == h.get("verified_revision") for h in hosts)),
        ("Remote readiness", True, bool(hosts) and all(h.get("ready") is True for h in hosts))],
        failure="infrastructure" if row.get("status") == "blocked" else None, next_step=row.get("next_step"))


def campaign_record(store, cid):
    state = store.get("states", cid, {})
    qc = store.get("qc_receipts", cid) or {}
    accepted = store.get("acceptances", cid) or {}
    outputs = {a["id"]: a["sha256"] for a in state.get("artifacts", [])}
    registered = bool(outputs) and all(store.get("artifacts", k, {}).get("sha256") == v for k, v in outputs.items())
    return record("campaign", [
        ("execution", "technical_complete", state.get("status")),
        ("registered artifacts", True, registered),
        ("independent QC", True, qc.get("passed") is True and outputs == qc.get("artifacts")),
        ("reviewed QC receipt", True, bool(accepted) and accepted.get("qc_receipt_sha256") == digest(qc)
         and accepted.get("fingerprint") == state.get("fingerprint"))],
        failure="application" if state.get("status") == "failed" or qc.get("passed") is False else None)


def software_record(result):
    tests = result.get("tests", [])
    commands = [item["argv"] for item in tests if item.get("exit_code") == 0 and item.get("stdout_sha256")]

    def version(argv):
        return any(x in {"--version", "-V", "version"} or "packageVersion(" in x for x in argv)

    return record("software", [
        ("resolved environment", True, bool(result.get("resolved_fingerprint"))),
        ("executables", True, bool(commands) and commands == result.get("recipe", {}).get("tests")),
        ("version probe", True, any(map(version, commands))),
        ("functional smoke test", True, any(not version(argv) or any("stopifnot(" in x for x in argv)
                                            for argv in commands))])


def _browser_evidence(observed):
    # The approved browser test must emit one structured observation after its assertions.
    import json
    for test in observed:
        if not test.get("passed"):
            continue
        for line in test.get("stdout", "").splitlines():
            if not line.startswith("AMAZONIA_BROWSER "):
                continue
            try:
                item = json.loads(line.partition(" ")[2])
            except (ValueError, RecursionError):
                continue
            if (isinstance(item, dict) and item.get("rendered") is True
                    and item.get("interaction_passed") is True and item.get("functional_passed") is True):
                return True
    return False


def code_record(params, result):
    pre = result.get("preflight") or {}
    tests = params.get("preflight_tests", [])
    observed = pre.get("checks", [])
    objective = params.get("objective", "").casefold()
    bug = bool(params.get("reproduction_test")) or bool(re.search(r"\b(fix|bug|regression|repair)\b", objective))
    domain = "bug_repair" if bug else "code"
    checks = [("independent suite", True, bool(tests) and pre.get("passed") is True
               and [x["argv"] for x in observed if x.get("passed")] == tests),
              ("stable candidate", True, pre.get("worktree_unchanged_during_tests"))]
    if tests:
        useful = [x for x in observed if x.get("argv") and
                  x["argv"][0].lower() not in {"echo", "true", "printf", "exit"} and
                  not re.search(r"(?im)^\s*(?:ran 0 tests|no tests ran|collected 0 items)\b",
                                x.get("stdout", "") + "\n" + x.get("stderr", ""))]
        checks.append(("nonempty test coverage", True, bool(useful)))
    if params.get("write"):
        checks.append(("reviewable patch", True, (pre.get("patch") or {}).get("replayed")))
    if bug:
        checks.append(("reproduction", True, result.get("reproduction", {}).get("reproduced")))
    if params.get("output_checks"):
        domain = "analysis" if any("sum_from" in item for item in params["output_checks"]) else "file"
        checks.append(("output validation", True, bool(pre.get("artifacts"))
                       and all(item.get("passed") for item in pre["artifacts"])))
    if re.search(r"\b(browser|web app|webpage|frontend|web ui)\b", objective):
        domain = "web"
        checks.append(("rendering and interaction", True, _browser_evidence(observed)))
    return record(domain, checks, failure="infrastructure" if pre.get("infrastructure_failure") else None)


def _assess(action, params, result):
    if action == "browser_check":
        views = result.get("viewports", [])
        return record("web", [("approved files", params["hashes"], result.get("hashes")),
                              ("desktop and mobile", [1280, 390], [r["width"] for r in views
                               if r.get("passed") is True and r.get("sha256")]),
                              ("interaction", True, result.get("passed"))],
                      failure=None if result.get("passed") else "browser")
    if action == "investigate_code" and params.get("acceptance"):
        summary = result.get("synthesis", {})
        return record("candidate_review", [
            ("batch completed", "completed", result.get("status")),
            ("inspected independent patches", "reviewed", summary.get("review")),
            ("selected candidate", True, bool(summary.get("selected_worktree")))],
            next_step="Review the selected patch, failed tasks and outstanding evidence before publication.")
    if action == "evaluate_learning_update":
        return record("paired_learning", [("no regressions", 0, result.get("regressions")),
                      ("held-out improvement", True, bool(result.get("held_out_gains"))),
                      ("paired evaluation", True, result.get("passed"))])
    if action == "code_task":
        return code_record(params, result)
    if action == "test_worktree":
        return record("code", [("exit code", 0, result.get("exit_code")),
                               ("stable candidate", True, result.get("worktree_unchanged_during_tests"))],
                      failure="application" if result.get("passed") is False else None)
    if action == "install_software":
        return software_record(result)
    if action == "accept_campaign":
        return record("campaign", [("approved contract", params["fingerprint"], result.get("fingerprint")),
                                   ("registered outputs", True, bool(result.get("artifacts"))),
                                   ("reviewed QC receipt", True, bool(result.get("qc_receipt_sha256")))])
    if action in {"submit_campaign", "submit_scientific_qc", "resume_campaign", "register_input"}:
        return record("campaign" if action != "register_input" else "input",
                      [("scheduler receipt", True, bool(result.get("job_id"))), ("final outcome", True, None)],
                      next_step="Inspect scheduler accounting and verify the registered outputs and required QC.")
    if action in {"register_project", "register_remote_project"}:
        return record("repository", [("project", params["project"], result.get("id")),
                                     ("Git revision", True, bool(result.get("head")))])
    if action == "publish_worktree":
        return record("publication", [("commit", True, bool(result.get("commit"))),
                                      ("draft PR", True, bool(result.get("pull_request")) and result.get("draft"))])
    return record(action, [("independent outcome", True, None)])


def assess(proposal, result=None, error=None, *, no_effect=False):
    try:
        if error is not None and no_effect:
            outcome = record(proposal["action"], [], failure="precondition",
                             next_step="Nothing was executed. Correct the precondition, then propose a new action.")
        elif error is not None:
            outcome = record(proposal["action"], [], failure="infrastructure" if isinstance(error, OSError)
                             else "unresolved", next_step="Reconcile the saved action before any retry.")
        else:
            outcome = _assess(proposal["action"], proposal["parameters"], result)
        refusal = (getattr(error, "details", None) or {}).get("refusal") if error is not None else None
        if isinstance(refusal, str):
            outcome["refusal"] = refusal  # a structured marker, e.g. a code_task continuation refusal
        outcome["approval"] = proposal["fingerprint"]
        outcome["result_sha256"] = digest(result)
        return outcome
    except Exception:
        # Receipt collection must never turn a completed effect into a request to replay it.
        return record(proposal["action"], [], next_step="Inspect the recorded result. Verification was incomplete.")
