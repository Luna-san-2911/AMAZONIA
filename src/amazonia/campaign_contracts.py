"""Approve immutable campaign records and verify their fingerprints on load."""
from . import __version__
from .models import Campaign
from .registry import Registry
from .storage import Blocked, Store


def approve(store: Store, c: Campaign, roots: list[str]) -> dict:
    if c.version != __version__:
        raise Blocked("Campaign runtime version mismatch")
    # Hold immutable contracts in a separate category; acceptance must be
    # invoked by the trusted control plane, not by an LLM tool.
    # Validate authorization scope without writing the workspace.
    reg = Registry(store, roots)
    workspace = reg.path(c.workspace)
    if workspace in reg.roots:
        raise Blocked("Campaign must use a dedicated subdirectory")
    with store.transaction("contracts"):
        # Reject cycles among known campaigns, including forward references.
        graph = {r["contract"]["id"]: set(r["contract"].get("depends_on", []))
                 for r in store.items("contracts")}
        graph[c.id] = set(c.depends_on)
        visiting, done = set(), set()
        def visit(node):
            if node in visiting:
                raise Blocked("Cyclic campaign dependency")
            if node in done:
                return
            visiting.add(node)
            for dep in graph.get(node, ()):
                visit(dep)
            visiting.remove(node)
            done.add(node)
        for node in graph:
            visit(node)
        old = store.get("contracts", c.id)
        rec = {"contract": c.record(), "fingerprint": c.fingerprint}
        if old and old != rec:
            raise Blocked("Existing campaign has a different contract")
        if not old:
            store.put("contracts", c.id, rec)
    return rec


def load_contract(store: Store, campaign_id: str) -> Campaign:
    rec = store.get("contracts", campaign_id)
    if not rec:
        raise Blocked("No approved campaign")
    c = Campaign.load(rec["contract"])
    if c.fingerprint != rec["fingerprint"] or c.version != __version__:
        raise Blocked("Contract fingerprint or runtime version mismatch")
    return c
