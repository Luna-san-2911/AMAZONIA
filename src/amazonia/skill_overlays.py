"""Read and validate advisory skill overlays without importing the update executor."""
from .storage import Blocked, digest, ident


def _asset_key(kind, name):
    return "asset-" + digest([kind, name])[:32]


def _record(store, update):
    row = store.get("learning_updates", ident(update))
    if (not row or digest(row["candidate"]) != row["candidate_sha256"]
            or digest(row["baseline"]) != row["expected_baseline"]):
        raise Blocked("Unknown or changed learning update")
    fields = ("repository", "kind", "name", "candidate", "expected_baseline",
              "instincts", "path", "packaged_sha256", "instinct_revisions")
    if "u-" + digest({k: row[k] for k in fields})[:40] != update:
        raise Blocked("Learning candidate identity changed")
    return row


def effective_asset(store, kind, name, packaged):
    """Local overlay is advisory and pinned to the installed package revision."""
    current = store.get("learning_active_assets", _asset_key(kind, name))
    if not current:
        return packaged
    row = _record(store, current["update"])
    if row["kind"] != kind or row["name"] != name:
        raise Blocked("Learning overlay target mismatch")
    if digest(packaged) == row["candidate_sha256"]:
        return packaged  # upstream has merged this exact improvement
    if digest(packaged) != row["packaged_sha256"]:
        # A new packaged revision wins over a stale local overlay.
        # The learning status view exposes the conflict; no stale advice is applied.
        return packaged
    return row["candidate"]
