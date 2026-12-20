"""Read-only projections of saved Home receipts shared by chat and Hub."""
from .providers import parse_model
from .storage import Blocked, digest, ident


def session_metrics(store, row):
    checkpoint = store.get("egin_sessions", row["egin_checkpoint"], {})
    stats = checkpoint.get("stats", {})
    context = checkpoint.get("context_usage", {})
    try:
        provider, model = parse_model(row["model"])
    except (Blocked, ValueError):
        provider, model = "unknown", "unknown"
    probe = store.get("model_probes", digest(row["model"]), {})
    return {"id": row["id"], "model": model, "provider": provider,
            "probe": probe.get("status"), "checked_at": probe.get("observed_at"),
            "context": {k: context[k] for k in ("utilization_pct", "limit_tokens", "compactions", "pressure")
                        if type(context.get(k)) in (bool, int, float)},
            "usage": {k: stats[k] for k in ("input_tokens", "output_tokens", "total_tokens",
                                          "prompt_tokens", "completion_tokens")
                      if type(stats.get(k)) is int and stats[k] >= 0}}


def campaigns(store):
    records = []
    for item in store.items("delegations"):
        contract = item["contract"]
        key = ident(contract["id"])
        watch = store.get("campaign_watch", key, {})
        matching = bool(item.get("fingerprint")) and watch.get("fingerprint") == item["fingerprint"]
        result = watch["result"] if matching else item.get("response", {})
        job = result.get("job_id")
        records.append({"id": key, "project": contract["project"], "host": contract["host"],
                        "dispatch": item["status"], "state": result.get("state"),
                        "job": str(job) if str(job).isdecimal() else None,
                        "observed_at": watch.get("observed_at") if matching else None,
                        "cpu_minutes_limit": contract.get("max_cpu_minutes"),
                        "gpu_minutes_limit": contract.get("max_gpu_minutes")})
    return sorted(records, key=lambda r: r["observed_at"] or 0, reverse=True)[:25]


def outcomes(proposals):
    rows = []
    for item in proposals:
        if item.get("status") == "pending":
            continue
        proof = item.get("verification") or {}
        # Historical metadata only. The terminal revalidates live worktree evidence.
        row = {k: item[k] for k in ("id", "session", "action", "status")}
        row["verification"] = proof.get("status", "unverified")
        row["observed_at"] = proof.get("observed_at")
        if item["action"] == "browser_check":
            row["viewports"] = [{"width": r["width"], "passed": r["passed"], "sha256": r.get("sha256")}
                                for r in (item.get("result") or {}).get("viewports", [])]
        if item["action"] == "visual_review":
            evidence = (item.get("result") or {}).get("artifact", {})
            row["artifact"] = {k: evidence[k] for k in ("sha256", "format", "raster_width", "raster_height",
                                                         "page", "pages") if k in evidence}
        rows.append(row)
        if len(rows) == 25:
            break
    return rows
