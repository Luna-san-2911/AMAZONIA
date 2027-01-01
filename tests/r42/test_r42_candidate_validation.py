from amazonia.candidate_validation import validate_candidate


def _candidate(raw, *, kind="preference", span=None):
    span = span or raw
    start = raw.index(span)
    return {
        "project": "repo-1", "name": "heatmap-palette", "type": kind,
        "description": "Viridis heatmaps", "text": "Use viridis for heatmaps.",
        "support": {"start": start, "end": start + len(span)},
    }


def _validate(raw, candidate=None, **kw):
    return validate_candidate(candidate or _candidate(raw), raw_input=raw,
                              turn_ordinal=kw.get("turn_ordinal", 3),
                              active_project=kw.get("active_project", "repo-1"))


def test_accepts_grounded_preference_and_returns_bounded_data_without_span():
    raw = "For figures, I prefer viridis palette for heatmaps by default."
    span = raw[4:]
    result = _validate(raw, _candidate(raw, span=span))
    assert result == {"accepted": True, "candidate": {
        "project": "repo-1", "name": "heatmap-palette", "type": "preference",
        "description": "Viridis heatmaps", "text": "Use viridis for heatmaps.",
        "why": "", "revision": "", "source": "researcher", "evidence": "turn:3",
    }}
    assert span not in repr(result)


def test_unicode_offsets_are_character_offsets_and_booleans_are_not_offsets():
    raw = "🧪 For figures, I prefer viridis palette for heatmaps by default."
    span = "I prefer viridis palette for heatmaps by default."
    candidate = _candidate(raw, span=span)
    assert _validate(raw, candidate)["accepted"] is True
    candidate["support"] = {"start": True, "end": len(raw)}
    assert _validate(raw, candidate)["accepted"] is False


def test_rejects_bad_envelopes_offsets_and_project_bindings():
    raw = "I prefer viridis palette for heatmaps by default."
    base = _candidate(raw)
    cases = []
    for extra in ({"quote": raw}, {"evidence": raw}, {"credential": "sk-r42SyntheticKey000000000000"}):
        cases.append(base | extra)
    cases.extend([
        base | {"support": {"start": 0, "end": len(raw) + 1}},
        base | {"support": {"start": -1, "end": len(raw)}},
        base | {"support": {"start": 0, "end": 7}},
        base | {"support": {"start": 1.0, "end": 12}},
    ])
    for candidate in cases:
        assert _validate(raw, candidate)["accepted"] is False
    assert _validate(raw, base, active_project="other-project")["accepted"] is False
    assert _validate(raw, base, turn_ordinal=True)["accepted"] is False


def test_rejects_negated_quoted_attributed_and_ambiguous_evidence():
    examples = [
        'I do not prefer viridis palette for heatmaps by default.',
        'I prefer "viridis palette for heatmaps" by default.',
        'A colleague said I prefer viridis palette for heatmaps by default.',
        'Maybe I prefer viridis palette for heatmaps by default.',
    ]
    for raw in examples:
        candidate = _candidate(raw)
        assert _validate(raw, candidate)["accepted"] is False


def test_rejects_excerpt_reuse_and_credentials_in_candidate_or_span():
    raw = "I prefer viridis palette for heatmaps by default."
    exact = _candidate(raw)
    exact["text"] = raw
    assert _validate(raw, exact)["accepted"] is False
    secret = "I prefer sk-r42SyntheticKey000000000000 for heatmaps by default."
    assert _validate(secret, _candidate(secret))["accepted"] is False
    credential_candidate = _candidate(raw) | {"why": "token=synthetic-secret-value"}
    assert _validate(raw, credential_candidate)["accepted"] is False
    for field in ("description", "text"):
        candidate = _candidate(raw) | {field: "sk-r42SyntheticKey000000000000"}
        assert _validate(raw, candidate)["accepted"] is False


def test_declines_receipt_claims_and_unsupported_types_without_leaking_input():
    raw = "I prefer viridis palette for heatmaps by default."
    receipt = _candidate(raw) | {"support": {"receipt_id": "receipt-123"}}
    unsupported = _candidate(raw, kind="reference")
    assert _validate(raw, receipt) == {"accepted": False, "reason": "candidate_refused"}
    assert _validate(raw, unsupported)["accepted"] is False
    assert raw not in repr(_validate(raw, receipt))


def test_accepts_a_direct_correction_when_claim_terms_are_grounded():
    raw = "Correction: please change atlas labels to lower case from now on."
    candidate = {
        "project": "repo-1", "name": "atlas-labels", "type": "correction",
        "description": "Atlas labels lower case", "text": "Atlas lower case labels now.",
        "support": {"start": 0, "end": len(raw)},
    }
    assert _validate(raw, candidate)["accepted"] is True
