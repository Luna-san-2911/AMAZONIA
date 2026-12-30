"""Human-readable proposals that preserve explicit consent and exact receipts.

The full immutable contract remains in the signed local proposal record and
can be displayed on demand. The summary never authorizes a model action.
"""
from __future__ import annotations

import json
from .storage import digest

def _parameters(payload: dict) -> list[str]:
    """The generic approval text: every parameter, each cut at 200 characters."""
    rows = []
    # Authoritative details remain inspectable. Simple actions show a
    # bounded preview; never embed secrets or entire documents by default.
    for key, value in payload.items():
        text = json.dumps(value, ensure_ascii=False, default=str)
        rows.append(f"{key}: {text[:200]}" + ("…" if len(text) > 200 else ""))
    return rows


def describe(record: dict, *, brief: bool = False) -> str:
    from .action_registry import registry
    action = record["action"]
    payload = record["parameters"]
    rows = [f"Proposal {record['id']} · {action.replace('_', ' ')}",
            f"Receipt: {record['fingerprint'][:20]} (SHA256-bound proposal)"]
    known = registry().actions.get(action)
    rows += known.summary(payload, record) if known and known.summary else _parameters(payload)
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
