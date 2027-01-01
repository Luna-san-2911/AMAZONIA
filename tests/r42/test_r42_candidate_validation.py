from amazonia.candidate_validation import validate_candidate


def _candidate(raw, *, kind="preference", span=None):
    span = span or raw
    start = raw.index(span)
    return {
        "project": "repo-1", "name": "heatmap-palette", "type": kind,
        "description": "Viridis palette heatmaps", "text": "Use viridis palette for heatmaps.",
        "support": {"start": start, "end": start + len(span)},
    }


def _validate(raw, candidate=None, **kw):
    return validate_candidate(candidate or _candidate(raw), raw_input=raw,
                              turn_ordinal=kw.get("turn_ordinal", 3),
                              active_project=kw.get("active_project", "repo-1"))


def test_accepts_grounded_preference_and_returns_bounded_data_without_span():
    raw = "For figures, I prefer viridis palette for heatmaps by default."
    span = raw
    result = _validate(raw, _candidate(raw, span=span))
    assert result == {"accepted": True, "candidate": {
        "project": "repo-1", "name": "heatmap-palette", "type": "preference",
        "description": "Viridis palette heatmaps", "text": "Use viridis palette for heatmaps.",
        "why": "supported by this turn", "revision": "", "source": "researcher", "evidence": "turn:3",
    }}
    assert span not in repr(result)


def test_unicode_offsets_are_character_offsets_and_booleans_are_not_offsets():
    raw = "🧪 For figures, I prefer viridis palette for heatmaps by default."
    candidate = _candidate(raw, span=raw)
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


def test_offsets_must_cover_quote_and_negation_context_outside_the_selected_phrase():
    quoted = '"I prefer viridis palette for heatmaps by default."'
    quoted_candidate = _candidate(quoted, span=quoted[1:-2])
    assert _validate(quoted, quoted_candidate)["accepted"] is False

    negated = "I do not prefer viridis palette for heatmaps by default."
    start = negated.index("prefer")
    partial = _candidate(negated, span=negated[start:-1])
    assert _validate(negated, partial)["accepted"] is False


def test_rejects_reversed_relationships_and_malformed_falsey_why_values():
    raw = "I prefer palette viridis for heatmaps by default."
    reversed_claim = _candidate(raw) | {
        "description": "Viridis palette", "text": "Viridis palette for heatmaps.",
    }
    assert _validate(raw, reversed_claim)["accepted"] is False

    raw = "I prefer viridis palette for heatmaps by default."
    for why in (0, False, [], None):
        candidate = _candidate(raw) | {"why": why}
        assert _validate(raw, candidate)["accepted"] is False


def test_shared_project_scope_is_allowed_and_model_rationale_is_not_retained():
    raw = "I prefer viridis palette for heatmaps by default."
    candidate = _candidate(raw) | {"project": "", "why": "a fabricated reason"}
    result = _validate(raw, candidate, active_project="repo-1")
    assert result["accepted"] is True
    assert result["candidate"]["project"] == ""
    assert result["candidate"]["why"] == "supported by this turn"
    assert "fabricated reason" not in repr(result)


def test_rejects_dropped_qualifiers_and_statement_level_attribution_or_negation():
    cases = [
        ("I prefer only viridis palette for heatmaps by default.", "I prefer only viridis palette for heatmaps by default."),
        ("I prefer viridis palette for heatmaps by default, not plasma.", "I prefer viridis palette for heatmaps by default, not plasma."),
        ("Someone said: I prefer viridis palette for heatmaps by default.",
         "I prefer viridis palette for heatmaps by default."),
        ("My colleague says: I prefer viridis palette for heatmaps by default.",
         "I prefer viridis palette for heatmaps by default."),
    ]
    for raw, selected in cases:
        candidate = _candidate(raw, span=selected)
        assert _validate(raw, candidate)["accepted"] is False

    raw = "I prefer only viridis palette for heatmaps by default."
    candidate = _candidate(raw) | {"description": "Viridis heatmaps", "text": "Use viridis for heatmaps."}
    assert _validate(raw, candidate)["accepted"] is False


def test_full_span_controls_accept_affirmative_preference_and_correction():
    preference = "I prefer viridis palette for heatmaps by default."
    assert _validate(preference, _candidate(preference))["accepted"] is True
    correction = "Correction: please change atlas labels to lower case from now on."
    candidate = {
        "project": "repo-1", "name": "atlas-labels", "type": "correction",
        "description": "Atlas labels lower case", "text": "Atlas labels lower case now.",
        "support": {"start": 0, "end": len(correction)},
    }
    assert _validate(correction, candidate)["accepted"] is True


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
        "description": "Atlas labels lower case", "text": "Atlas labels lower case now.",
        "support": {"start": 0, "end": len(raw)},
    }
    assert _validate(raw, candidate)["accepted"] is True
