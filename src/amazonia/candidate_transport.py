"""One-shot parsing and bounded results for the authenticated Egin candidate route."""
from __future__ import annotations

import hmac
import json

from .storage import digest
from .tool_errors import looks_credential


class _DuplicateKey(ValueError):
    pass


def _safe_result(result, decline):
    """Keep the native placeholder to one bounded note line or a fixed refusal."""
    if result in (decline, {"accepted": False, "reason": "candidate_refused"},
                  {"accepted": False, "reason": "write_uncertain",
                   "message": "The note write may have completed. Read the note and its revision before trying again."}):
        return dict(result)
    if (not isinstance(result, dict) or set(result) !=
            {"accepted", "operation", "project", "name", "revision", "line"}
            or result.get("accepted") is not True or result.get("operation") != "save"):
        return None
    for key, limit in (("project", 96), ("name", 96), ("revision", 16), ("line", 512)):
        value = result.get(key)
        if (not isinstance(value, str) or (key != "project" and not value) or len(value) > limit
                or any(ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF for char in value)
                or looks_credential(value)):
            return None
    return dict(result)


def handoff_candidate(capabilities, request, max_request, decline):
    """Parse one duplicate-free candidate, invoke its ephemeral callback and scrub input."""
    if (not isinstance(request, dict) or set(request) != {"session", "call_id", "raw_arguments"}
            or not isinstance(request["session"], str) or not request["session"]
            or not isinstance(request["call_id"], str) or not request["call_id"]
            or not isinstance(request["raw_arguments"], str)
            or len(request["raw_arguments"].encode("utf-8")) > max_request):
        capabilities._reject_candidate()
        if isinstance(request, dict):
            request.clear()
        return dict(decline)
    call_id = request["call_id"]
    key = request["session"], call_id
    raw_digest = digest(request["raw_arguments"])
    with capabilities._handoff_lock:
        if capabilities.candidate_session is not None and request["session"] != capabilities.candidate_session:
            capabilities._reject_candidate()
            request.clear()
            return dict(decline)
        previous = capabilities._handoff_results.get(key)
        if previous is not None:
            if hmac.compare_digest(previous["input"], raw_digest):
                result = dict(previous["result"])
                request.clear()
                return result
            capabilities._reject_candidate()
            request.clear()
            return dict(decline)
        if len(capabilities._handoff_results) >= 64:
            request.clear()
            return dict(decline)

        def unique_object(pairs):
            value = {}
            for name, item in pairs:
                if name in value:
                    raise _DuplicateKey("duplicate key")
                value[name] = item
            return value

        payload = None
        try:
            payload = json.loads(request["raw_arguments"], object_pairs_hook=unique_object)
            if (not isinstance(payload, dict) or set(payload) != {"action", "parameters"}
                    or payload.get("action") != "memory_candidate"
                    or not isinstance(payload.get("parameters"), dict)):
                result = dict(decline)
                capabilities._reject_candidate()
            elif capabilities.candidate_handoff is None:
                result = dict(decline)
                capabilities._reject_candidate()
            else:
                result = _safe_result(capabilities.candidate_handoff(request["session"], call_id, payload), decline)
                encoded = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
                if result is None or len(encoded.encode("utf-8")) > 4096:
                    result = dict(decline)
                    capabilities._reject_candidate()
        except Exception:  # noqa: BLE001 - malformed or ambiguous results stay content-free
            result = dict(decline)
            capabilities._reject_candidate()
        finally:
            if isinstance(payload, dict):
                payload.clear()
            request.clear()
        capabilities._handoff_results[key] = {"input": raw_digest, "result": dict(result)}
        return dict(result)
