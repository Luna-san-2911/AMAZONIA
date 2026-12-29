"""Human-readable proposals that preserve explicit consent and exact receipts.

The full immutable contract remains in the signed local proposal record and
can be displayed on demand. The summary never authorizes a model action.
"""
from __future__ import annotations

import json
from .storage import digest

def _campaign_review(payload):
    rows = []
    c = payload["contract"]
    rows += [f"Research objective: {c['objective']}",
             f"Project / host: {c['project']} / {c['host']}",
             f"Output workspace: {c['workspace']}",
             f"Steps: {len(c['steps'])}; maximum parallel: {c['max_parallel']}",
             f"Approved total CPU minutes: {c['max_cpu_minutes']}",
             f"Approved total GPU minutes: {c['max_gpu_minutes']}",
             f"Inputs: {', '.join(c['input_artifacts']) or 'none registered'}",
             f"Campaign dependencies: {', '.join(c['depends_on']) or 'none'}"]
    for s in c["steps"]:
        res = s["resources"]
        rows.append(f"  • {s['id']} ({s['kind']}): {res['cpus']} CPUs / "
                    f"{res['memory_mb']} MB / {res['minutes']} min; "
                    f"max attempts {s['max_attempts']}")
        if s["kind"] == "code":
            rows.append(f"    Coding goal: {s['agent_objective'][:250]}")
        else:
            rows.append("    Approved command: "
                        + " ".join(s["argv"])[:250])
        if s["max_memory_mb"] or s["max_minutes"]:
            rows.append("    Recovery ceilings: "
                        + str(s["max_memory_mb"] or res["memory_mb"]) + " MB, "
                        + str(s["max_minutes"] or res["minutes"]) + " min")
        if s.get("preflight_tests"):
            pre = s["preflight_resources"]
            rows.append("    Compute preflight: {} CPUs / {} MB / {} min".format(
                pre["cpus"], pre["memory_mb"], pre["minutes"]))
            for test in s["preflight_tests"]:
                rows.append("    Approved preflight argv: " + json.dumps(test))
        if s.get("software_environment"):
            rows.append("    Validated software environment: " + s["software_environment"])
        for rule in s.get("software_recovery", []):
            rows.append("    Approved dependency recovery: " + json.dumps(rule, sort_keys=True))
        rows.append(f"    Declared outputs: {', '.join(s['outputs']) or 'none'}")
    if payload.get("qc_plan"):
        quality = payload["qc_plan"]
        rows.append(f"Independent QC evaluator: {quality['validator']}")
        rows.append(f"QC fingerprint: {quality['validator_sha256']}")
        for item in quality["criteria"]:
            rows.append(f"    Required QC: {item['metric']} {item['operator']} {item['threshold']}")
        rows.append("Scientific acceptance requires a separate reviewer signoff.")
    else:
        rows.append("Independent scientific QC must be approved separately before acceptance.")
    rows.append(f"Exact campaign fingerprint: {payload['fingerprint']}")
    return rows


def _investigation_review(action, payload):
    rows = []
    if payload.get("acceptance"):
        rows += ["WRITABLE isolated candidates. No merge or publication.",
                 "Shared independent acceptance " + json.dumps(payload["acceptance"], sort_keys=True)]
    access = "Candidate project" if payload.get("acceptance") else "Read-only project"
    rows += [f"{access}: {payload['project']}", f"Model: {payload['model']}",
             f"Concurrent investigations: up to {payload['parallel']}"]
    if action == "investigate_dossier":
        rows += [f"Dossier: {payload['dossier_id']}", f"Evidence digest: {payload['evidence_digest']}",
                 f"Include abstract excerpts: {'yes' if payload['include_abstracts'] else 'no'}"]
    else:
        rows.append(f"Revision: {payload['source_revision']}")
    if "max_worker_seconds" in payload:
        rows.append(f"Maximum combined worker time {payload['max_worker_seconds']}s")
    for task in payload["tasks"]:
        dependencies = ", ".join(task["depends_on"]) or "none"
        rows.append(f"{task['id']} [{task.get('role', 'read-only')}] ({task['seconds']}s; dependencies {dependencies}) — {task['objective']}")
    return rows


def describe(record: dict, *, brief: bool = False) -> str:
    action = record["action"]
    payload = record["parameters"]
    rows = [f"Proposal {record['id']} · {action.replace('_', ' ')}",
            f"Receipt: {record['fingerprint'][:20]} (SHA256-bound proposal)"]
    if action == "authorize_project":
        g = payload["grant"]
        rows += [f"RESEARCH PROJECT-WIDE AUTHORIZATION: {g['id']}",
                 f"Scientific objective: {g['objective'][:400]}",
                 f"Host/workspace: {g['host']} / {g['workspace']}",
                 f"Pinned methodology: {g['method']} ({g['method_revision'][:12]})",
                 f"Scope: {g['method_scope'][:360]}",
                 f"Model: {g['model']}",
                 f"Concurrent campaigns: {g['max_parallel']}; up to five independent projects globally",
                 f"Campaign ceiling: {g['max_campaigns']} ; reasoning turns: {g['max_reasoning_turns']}",
                 f"Approved TOTAL CPU-minutes: {g['max_cpu_minutes']}",
                 f"Approved TOTAL GPU-minutes: {g['max_gpu_minutes']}",
                 f"Controller allocation: {g['controller']}",
                 f"Per-step ceiling: {g['step_ceiling']}",
                 f"Permitted executables: {', '.join(g['permitted_executables']) or 'none'}",
                 f"Scoped Git projects: {', '.join(g['code_projects']) or 'none'}",
                 f"Registered scientific inputs: {', '.join(g['input_artifacts']) or 'none'}",
                 f"Independent QC: {g['qc_validator'] or 'NOT configured; scientific acceptance will be blocked'}",
                 f"Local learning: {g['auto_learning']}; Entire session capture: {g['entire_capture']}",
                 "One trusted terminal y/N authorizes bounded tasks and automatic recovery.",
                 "Methodological changes, scope expansion and scientific acceptance require your opinion.",
                 "No automatic GitHub PR, push, merge or cross-project publication.",
                 f"IMMUTABLE PROJECT FINGERPRINT: {payload['fingerprint']}"]
    elif action in {"pause_project", "resume_project"}:
        rows += [f"Remote/project: {payload['host']} / {payload['project']}",
                 "Pause prevents new tasks; already running SLURM allocations are not cancelled."]
    elif action == "answer_project":
        rows += [f"Remote/project: {payload['host']} / {payload['project']}",
                 f"Open question: {payload['question']}",
                 "Researcher answer (in full): " + json.dumps(payload["answer"], ensure_ascii=False),
                 "Drafted by the assistant; approving makes it your answer.",
                 "Unblocks only this question. The approved grant, its fingerprint and scope are unchanged."]
    elif action == "authorize_entire_capture":
        rows += [f"Git project: {payload['project']}",
                 f"Entire local session capture: {payload['enabled']}",
                 "Requires explicit Entire hooks and manual checkpoint upload policy.",
                 "Transcripts may contain sensitive data. No automatic publication."]
    elif action == "submit_campaign":
        rows.extend(_campaign_review(payload))
    elif action == "submit_scientific_qc":
        plan = payload["plan"]
        rows += [f"Scientific campaign: {plan['campaign']}",
                 f"Approved evaluator: {plan['validator']}",
                 f"Evaluator SHA256: {plan['validator_sha256']}",
                 f"Resource allocation: {plan['resources']}"]
        for row in plan["criteria"]:
            rows.append(f"    Scientific threshold: {row['metric']} {row['operator']} {row['threshold']}")
        rows.append("Scientific acceptance still requires a separate researcher approval.")
    elif action == "authorize_entire_review":
        rows += [f"Project: {payload['project']}",
                 "Read-only Entire Trail and findings access: " +
                 ("ENABLED; may expose development discussions to Core"
                  if payload['enabled'] else "DISABLED"),
                 "Global Entire activity and unrelated projects remain inaccessible."]
    elif action == "register_input":
        rows += [f"Host: {payload['host']}",
                 f"Immutable input ID: {payload['key']}",
                 f"Existing source path: {payload['path']}",
                 "Verification: SHA256 on scheduled compute node",
                 f"Expected checksum: {payload.get('expected_sha256') or 'compute and record'}"]
        r = payload["resources"]
        rows.append(f"Hashing allocation: {r['cpus']} CPUs, "
                    f"{r['memory_mb']} MB, {r['minutes']} minutes")
    elif action in {"pause_campaign", "resume_campaign", "accept_campaign"}:
        rows += [f"Host / campaign: {payload['host']} / {payload['id']}"]
        if action == "accept_campaign":
            rows += [f"Scientific evidence: {payload['evidence'][:300]}",
                     f"Fingerprint: {payload['fingerprint']}"]
    elif action == "register_host":
        host = payload["host"]
        rows += [f"SSH alias: {host['ssh_alias']}", f"Host ID: {host['id']}",
                 f"Pinned revision: {host['revision']}",
                 f"Authorized roots: {', '.join(payload['roots'])}"]
    elif action == "install_software":
        recipe = payload["recipe"]
        rows += [f"Backend: {recipe['backend']}",
                 f"Walltime limit: {recipe['timeout']} seconds",
                 "Target: new isolated Home software environment",
                 "Sources: " + (", ".join(recipe["packages"]) if recipe["backend"] == "conda" else recipe["image"])]
        for test in recipe["tests"]:
            rows.append("    Smoke test: " + json.dumps(test))
        rows.append("Third-party installation executes code; site policy and trust must be reviewed.")
    elif action == "browser_check":
        rows += ["Run project JavaScript in disposable sandboxed Chromium contexts at desktop and mobile sizes.",
                 "Save local screenshots. Approved files and interaction " + json.dumps(payload, sort_keys=True)]
    elif action == "inspect_local":
        rows += [f"Read only: {payload.get('project') or 'registered root'} / {payload['path']} "
                 f"(offset {payload['offset']})", "The model receives the contents as untrusted data."]
    elif action == "visual_review":
        rows += [f"Artifact: {payload['project']} / {payload['path']} (page {payload['page']})",
                 f"Destination: {payload['endpoint']} · {payload['model']}",
                 f"Purpose: {payload['question']}", f"Source SHA-256: {payload['sha256']}",
                 "One reduced-resolution PNG will be sent to this model endpoint."]
    elif action in {"investigate_code", "investigate_dossier"}:
        rows += _investigation_review(action, payload)
    elif action == "code_task":
        rows += [f"Project: {payload['project']}",
                 f"Goal: {payload['objective'][:300]}",
                 f"Code edits: {'allowed in sandbox' if payload.get('write') else 'read-only'}",
                 f"Max execution: {payload.get('timeout', 600)} seconds",
                 f"Sandbox test reserve: {payload.get('preflight_timeout', 180)} seconds" if payload.get("preflight_tests") else "No automatic preflight tests specified",
                 "Approved preflight tests: " + json.dumps(payload.get("preflight_tests", []))[:1500],
                 "Max automatic sandbox repairs: {}".format(payload.get("max_preflight_repairs", 1)),
                 "Egin traces stay local; no automatic transcript export."]
        if record.get("tests_note"):
            rows.append(record["tests_note"])
        if payload.get("regression_paths"):
            rows.append("New regression files authorized for creation " + json.dumps(payload["regression_paths"]))
        if payload.get("output_checks"):
            rows.append("Required output checks " + json.dumps(payload["output_checks"], sort_keys=True))
        if reproduction := payload.get("reproduction_test"):
            rows.append(f"Regression check {reproduction['test']} must exit {reproduction['exit_code']} "
                        "before edits and pass in final verification.")
            if reproduction.get("failure_contains"):
                rows.append("Required failure signature: " + json.dumps(reproduction["failure_contains"]))
        if payload.get("preflight_tests") and payload.get("write") and payload.get("max_preflight_repairs", 1):
            rows.append("The worker may spend one repair round on diagnostic tests. Final verification is reserved.")
        if payload.get("exploration_seconds"):
            rows.append(f"Model-selected sandbox commands: up to {payload['exploration_seconds']} seconds, "
                        "eight calls, and no network. Only independent final checks can verify completion.")
    elif action == "learn_instinct":
        rows += [f"Operation: {payload['operation']}; role: {payload['role']}",
                 f"Scope: {payload['project'] or 'GLOBAL (explicitly generalized feedback)'}",
                 f"Name: {payload['name']}; prior: {payload['expected_revision'] or 'new'}"]
        if payload["operation"] == "record":
            rows += [f"Trigger: {payload['trigger']}", f"Behavior: {payload['action']}",
                     f"Source: {payload['source']}; evidence: {payload['evidence']}"]
        rows.append("Advisory learning only; cannot change permissions or scientific QC.")
    elif action == "prepare_learning_update":
        rows += [f"Repository: {payload['repository']}", f"Asset: {payload['path']}",
                 f"Baseline digest: {payload['expected_baseline']}",
                 "Creates one local candidate file in an isolated worktree; no activation or upload.",
                 "Review the complete replacement Markdown with details before approval."]
    elif action == "evaluate_learning_update":
        rows += [f"Update: {payload['update']}", f"Model: {payload['model']}",
                 f"Walltime: {payload['timeout']} seconds; at most {4 * len(payload['cases'])} model steps",
                 "Paired synthetic evaluation. Review the complete independent expected answers with details.",
                 "No real tools, HPC effects, monetary ceiling guarantee or scientific acceptance."]
    elif action == "control_learning_update":
        rows += [f"Update: {payload['update']}", f"Operation: {payload['operation']}",
                 "Local advisory asset overlay only; no Git push or permission changes."]
    elif action == "set_evolution_enabled":
        rows += [f"Immutable policy ID: {payload['policy_id']}",
                 "Future experiments: " + ("RESUME" if payload["enabled"] else "PAUSE"),
                 "Existing running evaluations are not cancelled automatically."]
    elif action in {"start_evolution", "schedule_evolution"}:
        rows += [f"Policy: {payload['policy_id']}",
                 f"Benchmark directory: {payload['task_root']}",
                 f"Model: {payload['model']}",
                 "Protected seed and evaluator checksums required"]
    else:
        # Authoritative details remain inspectable. Simple actions show a
        # bounded preview; never embed secrets or entire documents by default.
        for key, value in payload.items():
            text = json.dumps(value, ensure_ascii=False, default=str)
            rows.append(f"{key}: {text[:200]}" + ("…" if len(text) > 200 else ""))
    if brief:
        return "\n".join([rows[0], *rows[2:5]])
    return "\n".join(rows) + ("\n\nUse 'details " + record["id"]
                             + "' to inspect the exact immutable parameters.")


def exact_parameters(record: dict) -> str:
    return json.dumps(record["parameters"], indent=2, ensure_ascii=False)



def trusted_qc_review(home, approval: dict) -> str:
    """Fetch independent QC evidence directly, never trust the model's summary."""
    if approval["action"] != "accept_campaign":
        return ""
    from .storage import Blocked
    parameters = approval["parameters"]
    result = home.remote_factory(home.host(parameters["host"])).request(
        "qc_status", id=parameters["id"])
    receipt = result.get("receipt")
    if not receipt or receipt.get("passed") is not True:
        raise Blocked("No independently passing scientific QC receipt to review")
    scheduler = result.get("scheduler_status", {})
    if (not scheduler or scheduler.get("state") != "COMPLETED"
            or scheduler.get("exit_code") != "0:0"):
        raise Blocked("Independent QC job has not completed successfully in Slurm")
    if receipt.get("fingerprint") != parameters["fingerprint"]:
        raise Blocked("QC fingerprint differs from selected campaign approval")
    checked = receipt.get("metrics", {})
    if not checked or not all(m.get("passed") is True for m in checked.values()):
        raise Blocked("Scientific QC evidence is incomplete or failing")
    lines = ["VERIFIED REMOTE QC RECEIPT — inspect metrics before approving:"]
    for metric, row in sorted(checked.items()):
        lines.append(f"  {metric}: measured {row.get('value')}; "
                     f"{row.get('operator')} {row.get('threshold')} — PASS")
    lines += [f"Validator SHA256: {receipt.get('validator_sha256', 'unknown')}",
              f"QC report SHA256: {receipt.get('report_sha256', 'unknown')}",
              f"Verified artifact IDs: {', '.join(sorted(receipt.get('artifacts', {})))}",
              "Independent evaluator output is evidence, not a guarantee that the methodology is correct."]
    return "\n".join(lines)
