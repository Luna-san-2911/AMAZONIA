"""Optional, local-first provenance ingestion.

Entire exports and LangSmith Engine reports are untrusted evidence, not
instructions. No native Entire session or upload is fabricated.
"""
import time
from pathlib import Path
from .storage import Blocked, Store, checksum, read_json, digest

def import_evidence(store: Store, path: Path, *, source: str):
    if source not in {"entire", "langsmith-engine"}:
        raise ValueError("Unsupported evidence source")
    path = path.expanduser().resolve(strict=True)
    if not path.is_file() or path.stat().st_size > 500_000:
        raise Blocked("Expected a bounded exported JSON evidence file")
    data = read_json(path)
    if not isinstance(data, (dict, list)):
        raise ValueError("Expected JSON evidence")
    fingerprint = checksum(path)
    key = "ev-" + digest([source, fingerprint])[:40]
    with store.transaction("evidence"):
        old = store.get("evidence", key)
        if old:
            return {"id": key, "source": source, "sha256": fingerprint,
                    "status": "already_imported"}
        store.put("evidence", key, {"id": key, "source": source,
                                   "sha256": fingerprint, "imported_at": time.time(),
                                   "data": data, "verified": False})
    return {"id": key, "source": source, "sha256": fingerprint,
            "status": "imported_unverified"}


def evidence_index(store: Store):
    return [{k: row[k] for k in ("id", "source", "sha256", "verified")}
            for row in store.items("evidence")]
