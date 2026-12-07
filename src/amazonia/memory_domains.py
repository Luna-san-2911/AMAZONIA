"""Explicit memory boundaries: scientific, development, and operational.

The three stores are intentionally *not* automatically copied into one
another. In particular, a biological research note cannot become a coding
session or a behavioral telemetry event without a separate authorization.
"""
from __future__ import annotations
from dataclasses import dataclass, asdict
from pathlib import Path
from .storage import Blocked, Store

DOMAINS = {
    "scientific": "Obsidian Home vault: hypotheses, references and research observations",
    "development": "Git/Entire and local Egin: code decisions, reviewed patches and private coding traces",
    "behavioral": "Local numeric/status telemetry and reviewed behavioral instincts; no automatic external diagnostics",
}

@dataclass(frozen=True)
class MemoryPolicy:
    scientific_home_only: bool = True
    development_capture_default: bool = False
    behavioral_export_default: bool = False
    external_engine_default: bool = False
    require_explicit_session_capture: bool = True

    def __post_init__(self):
        # Data must not silently move to external services as a default.
        if not self.scientific_home_only or self.development_capture_default \
                or self.behavioral_export_default or self.external_engine_default \
                or not self.require_explicit_session_capture:
            raise ValueError("Unsafe memory policy: automatic externalization is forbidden")

def describe_memory(store: Store) -> dict:
    from .provenance import evidence_index
    from .telemetry import verify_chain
    return {
        "domains": DOMAINS,
        "policy": asdict(MemoryPolicy()),
        "scientific": {"vault": "Home-only; see authorized Home.vault"},
        "development": {
            "entire": "authorized Trails and opt-in local Egin checkpoint capture; manual publication",
            "evidence_count": sum(e["source"] == "entire" for e in evidence_index(store)),
        },
        "behavioral": {
            "local_ledger": verify_chain(store),
            "reviewed_instincts": len([r for r in store.items("instincts") if r.get("active")]),
            "learning": "local, scoped, evidence-backed proposals and reversible advisory asset revisions",
            "external_transfer": "not automatic",
        },
    }
