"""Host-wide compute workload admission across scientific and validation jobs."""
from __future__ import annotations
from .storage import Blocked, Store

def active_count(store: Store, scheduler) -> int:
    """Conservatively count active step intents and nonterminal auxiliary jobs.

    Scheduler UNKNOWN counts as active; missing job IDs are unresolved intents,
    not permission to launch another workload. Caller holds host-job-capacity.
    """
    active = sum(1 for state in store.items("states")
                 for step in state.get("steps", {}).values()
                 if step.get("status") == "active")
    for category in ("qc_jobs", "input_jobs"):
        for job in store.items(category):
            if job.get("status") == "registered" and category == "input_jobs":
                continue
            jid = job.get("job_id")
            if not jid or not scheduler.status(jid).terminal:
                active += 1
    return active

def assert_capacity(store: Store, config: dict, scheduler) -> None:
    limit = config.get("policy", {}).get("max_active_steps", 1)
    if type(limit) is not int or limit < 1:
        raise Blocked("Configured max_active_steps must be a positive integer")
    if active_count(store, scheduler) >= limit:
        raise Blocked("Host-wide approved active-job capacity is exhausted")
