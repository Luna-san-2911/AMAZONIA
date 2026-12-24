"""Project-bound review receipts. Citation matching cannot establish scientific validity."""
import json
from time import time

from .research import review_material
from .storage import Blocked, digest, ident


def _text(value, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError("Missing or oversized review field")
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise ValueError("Invalid review text") from None
    return value.strip()


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Ambiguous duplicate review field")
    return result


def _parse(text, packet):
    data = json.loads(_text(text, 24000), object_pairs_hook=_unique)
    if not isinstance(data, dict) or set(data) != {"claims"}:
        raise ValueError("Expected claims")
    rows = data["claims"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= 6:
        raise ValueError("Invalid claim count")
    result = []
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"statement", "kind", "uncertainty", "citations"}:
            raise ValueError("Invalid claim fields")
        kind = row["kind"]
        if kind not in ("observation", "hypothesis", "gap"):
            raise ValueError("Invalid claim kind")
        refs = row["citations"]
        if not isinstance(refs, list) or len(refs) > 4 or (not refs and kind != "gap"):
            raise ValueError("Missing or excessive citations")
        citations = []
        for ref in refs:
            if not isinstance(ref, dict) or set(ref) != {"source", "quote"}:
                raise ValueError("Invalid citation")
            number = ref["source"]
            if type(number) is not int or not 1 <= number <= len(packet["sources"]):
                raise ValueError("Unknown source")
            source = packet["sources"][number - 1]
            quote = _text(ref["quote"], 200)
            field = next((key for key in ("title", "abstract_excerpt") if quote in source.get(key, "")), None)
            if not field:
                raise ValueError("Quotation absent from cited material")
            citations.append({"source": number, "quote": quote, "field": field,
                              "source_digest": digest(source), "doi": source["doi"], "url": source["url"]})
        result.append({"kind": kind, "statement": _text(row["statement"], 600),
                       "uncertainty": _text(row["uncertainty"], 400), "citations": citations})
    return result


def record(store, packet, options, session, question, text):
    try:
        claims = _parse(text, packet)
    except (ValueError, RecursionError) as error:
        reason = "Invalid review JSON" if isinstance(error, (json.JSONDecodeError, RecursionError)) else str(error)
        return {"trace_status": "untraceable", "claims": [], "reason": reason}
    row = {"project": packet["project"], "dossier_id": packet["dossier_id"],
           "packet_digest": digest(packet), "options": options, "review_session": session,
           "question_digest": digest(question), "review_digest": digest(text), "claims": claims,
           "recorded_at": time(), "scientifically_validated": False}
    key = "review-" + digest(row)
    store.put("claim_reviews", key, row)
    return lookup(store, row["project"], key)


def lookup(store, project, key):
    row = store.get("claim_reviews", ident(key))
    if not row or row["project"] != ident(project) or key != "review-" + digest(row):
        raise Blocked("Unknown or changed project review")
    try:
        packet = review_material(store, project, row["dossier_id"], **row["options"])
        status = "current" if digest(packet) == row["packet_digest"] else "stale"
    except (Blocked, ValueError, OSError, KeyError):
        status = "unavailable"
    return {**row, "review_id": key, "trace_status": status}


def recent(store, project, dossier):
    """Return receipt pointers only. Use lookup to recheck the packet."""
    ident(project)
    ident(dossier)
    rows = [row for row in store.items("claim_reviews")
            if row.get("project") == project and row.get("dossier_id") == dossier]
    return [{"review_id": "review-" + digest(row), "recorded_at": row["recorded_at"],
             "claim_count": len(row["claims"]), "question_digest": row["question_digest"]}
            for row in sorted(rows, key=lambda item: item["recorded_at"], reverse=True)[:10]]


def compare(store, project, left_key, right_key):
    """Inspect two current reviews against the same bounded dossier packet."""
    if left_key == right_key:
        raise ValueError("Choose two different review IDs")
    left = lookup(store, project, left_key)
    right = lookup(store, project, right_key)
    traces = [left["trace_status"], right["trace_status"]]
    result = {"project": project, "review_ids": [left_key, right_key],
              "trace_statuses": traces, "scientifically_validated": False}
    if traces != ["current", "current"]:
        return {**result, "status": "evidence_not_current"}
    if left["dossier_id"] != right["dossier_id"] or left["packet_digest"] != right["packet_digest"]:
        return {**result, "status": "different_packets"}

    def claim_rows(review):
        return [{"number": number, "kind": claim["kind"], "statement": claim["statement"],
                 "uncertainty": claim["uncertainty"],
                 "citations": [{key: ref[key] for key in ("source", "field", "quote")}
                               for ref in claim["citations"]]}
                for number, claim in enumerate(review["claims"], 1)]

    def sources(claims):
        return {ref["source"] for claim in claims for ref in claim["citations"]}

    def quotes(claim):
        return {(ref["source"], ref["field"], ref["quote"]) for ref in claim["citations"]}

    left_claims, right_claims = claim_rows(left), claim_rows(right)
    left_sources, right_sources = sources(left_claims), sources(right_claims)
    shared_quote_pairs = []
    for first in left_claims:
        for second in right_claims:
            overlap = quotes(first) & quotes(second)
            if overlap:
                shared_quote_pairs.append({"left_claim": first["number"], "right_claim": second["number"],
                                           "exact_quotes_in_common": len(overlap)})
    return {**result, "status": "comparable", "dossier_id": left["dossier_id"],
            "packet_digest": left["packet_digest"],
            "left_claims": left_claims, "right_claims": right_claims,
            "source_coverage": {"both": sorted(left_sources & right_sources),
                                "left_only": sorted(left_sources - right_sources),
                                "right_only": sorted(right_sources - left_sources)},
            "shared_quote_pairs": shared_quote_pairs,
            "note": "Untrusted review evidence. Source or quote overlap cannot establish agreement or validity."}
