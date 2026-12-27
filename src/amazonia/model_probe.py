"""Explicit synthetic test of the selected Egin route. No Home tools or project data."""
from secrets import token_hex
from tempfile import TemporaryDirectory
from pathlib import Path
from time import time, monotonic

from .egin_bridge import replay_safe_read
from .egin_runtime import EginSession, model_settings
from .providers import parse_model
from .route_context import CATEGORY, refresh, stored_record
from .storage import Blocked, Store, digest


def route(selection):
    provider, name = parse_model(selection)
    return {"provider": provider, "model": name}


def probe(store, selection, *, allow_external=False):
    public = route(selection)
    if public["provider"] != "ollama-local" and not allow_external:
        raise Blocked("External inference can incur charges. Confirm with --allow-external")
    # After the external-call confirmation: refresh a raised-ceiling route's context record.
    context = refresh(store, selection)
    settings, _ = model_settings(selection)
    nonce = token_hex(6)
    reads = []

    @replay_safe_read
    def read_marker(check: str) -> str:
        """Return the synthetic marker used for this connectivity check."""
        if check != "connectivity":
            raise ValueError("Expected connectivity check")
        reads.append(True)
        return nonce

    started = monotonic()
    with TemporaryDirectory(prefix="amazonia-probe-") as tmp:
        isolated = Store(Path(tmp))
        isolated.put("runtime", "egin", store.get("runtime", "egin", {}))
        record = stored_record(store, selection)
        if record:
            # The probe's new session then pins the same ceiling a new chat would.
            isolated.put(CATEGORY, digest(selection), record)
        agent = EginSession(isolated, "probe", selection, "Use only the synthetic marker tool.", [read_marker])
        try:
            reply = agent.turn("Call read_marker once with check set to connectivity. Return only the exact marker it supplies.",
                               max_steps=2, timeout=90)
            status = "verified" if len(reads) == 1 and reply["text"].strip() == nonce else "tool_check_failed"
        except (OSError, Blocked, ValueError):
            status = "unconfirmed"
    result = {**public, "status": status, "tool_calls": len(reads), "observed_at": time(),
              "seconds": round(monotonic() - started, 2), "transport": settings["provider"]}
    if context is not None:
        result["context"] = context
    store.put("model_probes", digest(selection), result)
    return result
