"""Approval text that serves several actions; each action folder imports the ones it shows."""

from __future__ import annotations

import json


def project_control(p, record):
    rows = []
    rows += [f"Remote/project: {p['host']} / {p['project']}",
             "Pause prevents new tasks; already running SLURM allocations are not cancelled."]
    return rows


def campaign_control(p, record):
    rows = []
    rows += [f"Host / campaign: {p['host']} / {p['id']}"]
    return rows


def investigation(p, source):
    rows = []
    if p.get("acceptance"):
        rows += ["WRITABLE isolated candidates. No merge or publication.",
                 "Shared independent acceptance " + json.dumps(p["acceptance"], sort_keys=True)]
    access = "Candidate project" if p.get("acceptance") else "Read-only project"
    rows += [f"{access}: {p['project']}", f"Model: {p['model']}",
             f"Concurrent investigations: up to {p['parallel']}"]
    if source == "investigate_dossier":
        rows += [f"Dossier: {p['dossier_id']}", f"Evidence digest: {p['evidence_digest']}",
                 f"Include abstract excerpts: {'yes' if p['include_abstracts'] else 'no'}"]
    else:
        rows.append(f"Revision: {p['source_revision']}")
    if "max_worker_seconds" in p:
        rows.append(f"Maximum combined worker time {p['max_worker_seconds']}s")
    for task in p["tasks"]:
        dependencies = ", ".join(task["depends_on"]) or "none"
        rows.append(f"{task['id']} [{task.get('role', 'read-only')}] ({task['seconds']}s; dependencies {dependencies}) — {task['objective']}")
    return rows


def evolution_run(p, record):
    rows = []
    rows += [f"Policy: {p['policy_id']}",
             f"Benchmark directory: {p['task_root']}",
             f"Model: {p['model']}",
             "Protected seed and evaluator checksums required"]
    return rows
