"""Pure, fail-closed validation for advisory Home memory candidates.

This module does not read or write memory and does not decide whether a turn
may commit. Its caller must supply the live raw message, ordinal, and project
binding; only bounded note fields and a local turn reference are returned.
"""
import re

from . import note_format
from .tool_errors import looks_credential

_FIELDS = frozenset({"project", "name", "type", "description", "text", "support", "why", "revision"})
_SUPPORT_FIELDS = frozenset({"start", "end"})
_RECEIPT_FIELDS = frozenset({"receipt_id"})
_TOKEN = re.compile(r"[^\W_]+", re.UNICODE)
_NEGATION = re.compile(
    r"\b(?:not|never|no longer|don't|do not|doesn't|does not|didn't|did not|"
    r"can't|cannot|won't|wouldn't|dislike|avoid|stop using|rather than)\b", re.I
)
_UNCERTAIN = re.compile(r"\b(?:maybe|perhaps|possibly|might|could|unsure|not sure|i think)\b", re.I)
_ATTRIBUTION = re.compile(
    r"\b(?:they|someone|the user|the researcher|a colleague|my colleague|my teammate)\s+"
    r"(?:said|says|wrote|writes|asked|asks|prefers?|likes?)\b|"
    r"\b(?:according to|quoted from|copied from|pasted from)\b", re.I
)
_PREFERENCE = re.compile(
    r"\b(?:i|we|our lab|the lab)\s+(?:really\s+|generally\s+)?"
    r"(?:prefer|prefers|like|likes|want|wants|would like)\b", re.I
)
_CORRECTION = re.compile(
    r"\b(?:correction\s*:|actually,?\s+(?:use|call|name|replace|change)\b|"
    r"please\s+(?:call|name|replace|change)\b|use\b.{1,80}\binstead\b)", re.I
)
_STOP = frozenset(
    "a an and are as at be by default for from is it of on or our please the this to use we with i".split()
)
_QUALIFIERS = frozenset(
    "only just always never exclusively solely unless except all every generally usually".split()
)
_REFUSAL = {"accepted": False, "reason": "candidate_refused"}


def _words(value):
    return [word.casefold() for word in _TOKEN.findall(value)]


def _clean_line(value, limit):
    return (isinstance(value, str) and bool(value.strip()) and len(value) <= limit
            and value == value.strip()
            and not any(ord(ch) < 32 or 0xD800 <= ord(ch) <= 0xDFFF for ch in value)
            and not any(ch in value for ch in "\r\n\v\f\x1c\x1d\x1e\x85\u2028\u2029")
            and not looks_credential(value))


def _clean_body(value):
    return (isinstance(value, str) and bool(value.strip()) and len(value) <= note_format.MAX_TEXT
            and not any((ord(ch) < 32 and ch not in "\n\t") or 0xD800 <= ord(ch) <= 0xDFFF for ch in value)
            and not looks_credential(value))


def _grounded(kind, span, description, body):
    if not span or any(mark in span for mark in ('"', "'", "`", "“", "”", "‘", "’", "\n", ">")):
        return False
    if _NEGATION.search(span) or _UNCERTAIN.search(span) or _ATTRIBUTION.search(span):
        return False
    marker = _PREFERENCE if kind == "preference" else _CORRECTION
    if not marker.search(span):
        return False
    marker = marker.search(span)
    if marker is None:
        return False
    # Keep a small phrase grammar: every substantive claim token must be
    # present in order, and adjacent claim tokens must be adjacent in source.
    # This rejects dropped qualifiers such as "only" and relation reversals.
    source_words = [word for word in _words(span[marker.end():]) if word not in _STOP]
    claim_words = [word for word in _words(description) if word not in _STOP]
    body_words = [word for word in _words(body) if word not in _STOP]
    if any(word in _QUALIFIERS and word not in claim_words for word in _words(span)):
        return False
    return bool(claim_words and body_words
                and _phrase_supported(claim_words, source_words)
                and _phrase_supported(body_words, source_words))


def _phrase_supported(needles, source):
    if any(word in _QUALIFIERS and word not in needles for word in source):
        return False
    width = len(needles)
    return any(source[index:index + width] == needles for index in range(len(source) - width + 1))


def _complete_statement(raw, start, end):
    """Require offsets to cover one whole punctuation-delimited statement."""
    left = max(raw.rfind(mark, 0, start) for mark in ".!?;\n") + 1
    right_candidates = [raw.find(mark, end) for mark in ".!?;\n"]
    right_candidates = [value for value in right_candidates if value >= 0]
    right = min(right_candidates) if right_candidates else len(raw)
    statement = raw[left:right]
    selected = raw[start:end]
    # Reject quote framing even when its delimiter falls just outside offsets.
    if any(mark in statement for mark in ('"', "'", "`", "“", "”", "‘", "’", ">")):
        return None
    # Attribution, negation, or uncertainty anywhere around the selected span
    # invalidates it, including framing such as "Someone said: ...".
    if _NEGATION.search(statement) or _UNCERTAIN.search(statement) or _ATTRIBUTION.search(statement):
        return None
    selected_text = selected.strip()
    if selected_text.endswith((".", "!", "?", ";")):
        selected_text = selected_text[:-1].rstrip()
    statement_text = statement.strip()
    if statement_text.endswith((".", "!", "?", ";")):
        statement_text = statement_text[:-1].rstrip()
    if selected_text != statement_text:
        return None
    return statement_text


def _copies_excerpt(span, values):
    words = _words(span)
    if len(words) >= 5:
        phrases = (" ".join(words[index:index + 5]) for index in range(len(words) - 4))
    else:
        phrase = " ".join(words)
        phrases = (phrase,) if len(phrase) >= 12 else ()
    normalized_values = [" ".join(_words(value)) for value in values]
    return any(phrase and any(phrase in value for value in normalized_values) for phrase in phrases)


def validate_candidate(parameters, *, raw_input, turn_ordinal, active_project):
    """Return bounded normalized candidate data or a fixed refusal.

    `active_project` must be the project established by the current live turn.
    Receipt-backed candidates are deliberately declined until trusted receipt
    verification is available to this pure validator.
    """
    if (not isinstance(parameters, dict) or set(parameters) - _FIELDS
            or not {"project", "name", "type", "description", "text", "support"} <= set(parameters)):
        return dict(_REFUSAL)
    support = parameters["support"]
    if isinstance(support, dict) and set(support) == _RECEIPT_FIELDS:
        return dict(_REFUSAL)
    if (not isinstance(raw_input, str) or not isinstance(turn_ordinal, int) or isinstance(turn_ordinal, bool)
            or not 1 <= turn_ordinal <= 999_999_999 or not isinstance(active_project, str)
            or not isinstance(parameters["project"], str)
            or parameters["project"] not in ("", active_project)):
        return dict(_REFUSAL)
    if (not isinstance(parameters["type"], str)
            or parameters["type"] not in {"preference", "correction"}
            or not note_format.valid_name(parameters["name"])
            or (parameters["project"] != "" and not _clean_line(parameters["project"], 96))
            or not _clean_line(parameters["description"], note_format.MAX_DESCRIPTION)
            or not _clean_body(parameters["text"])):
        return dict(_REFUSAL)
    # Rationale is server-authored: model prose can otherwise make an
    # unsupported claim or retain a quote outside the grounding check.
    why = "supported by this turn"
    submitted_why = parameters.get("why", "")
    revision = parameters.get("revision", "")
    if (not isinstance(submitted_why, str) or (submitted_why and not _clean_line(submitted_why, note_format.MAX_WHY))
            or not isinstance(revision, str)
            or (revision and not re.fullmatch(r"[0-9a-f]{16}", revision))):
        return dict(_REFUSAL)
    if (not isinstance(support, dict) or set(support) != _SUPPORT_FIELDS
            or not isinstance(support.get("start"), int) or isinstance(support.get("start"), bool)
            or not isinstance(support.get("end"), int) or isinstance(support.get("end"), bool)):
        return dict(_REFUSAL)
    start, end = support["start"], support["end"]
    if start < 0 or end < start or end > len(raw_input) or not 8 <= end - start <= 300:
        return dict(_REFUSAL)
    span = _complete_statement(raw_input, start, end)
    if span is None:
        return dict(_REFUSAL)
    if looks_credential(span) or not _grounded(
        parameters["type"], span, parameters["description"], parameters["text"]
    ):
        return dict(_REFUSAL)
    values = (parameters["name"], parameters["description"], parameters["text"], submitted_why)
    if _copies_excerpt(span, values):
        return dict(_REFUSAL)
    return {
        "accepted": True,
        "candidate": {
            "project": parameters["project"], "name": parameters["name"],
            "type": parameters["type"], "description": parameters["description"],
            "text": parameters["text"], "why": why, "revision": revision,
            "source": "researcher", "evidence": f"turn:{turn_ordinal}",
        },
    }
