"""Model-family profiles: the Home guidance a model family receives once, in its system prompt.

The family comes from the model name alone, never from the route URL, so one model gets the
same prompt through every gateway. Each listed family has its own file in agent/profiles/; any
other model uses generic.md. A listed family whose file is missing is an error, not a fallback. The Home prompt is part of the Egin binding, so a profile edit is
binding-breaking and needs a migration entry for settled checkpoints.
"""
from __future__ import annotations

from .providers import parse_model
from .skill_assets import AGENT
from .storage import Blocked
from .task_runtime import REPORTING_GUIDANCE

# Ordered (pattern in the lower-cased model name, family); the first match wins. Only families
# with their own profile file are listed.
FAMILIES = (("nemotron", "nemotron"),)
# Families that receive agent/bounded_turn.md on turns of at most SHORT_TURN_STEPS steps.
SHORT_TURN_FAMILIES = frozenset({"nemotron"})
SHORT_TURN_STEPS = 3


def family_of(selection):
    """The profile family of a provider:model selection; "generic" when no pattern matches."""
    try:
        model = parse_model(selection)[1].lower()
    except Blocked:
        return "generic"
    return next((family for pattern, family in FAMILIES if pattern in model), "generic")


def _profile(family):
    path = AGENT.joinpath("profiles", family + ".md")
    if not path.is_file():
        raise Blocked("Packaged model profile missing: " + family)
    return path.read_text(encoding="utf-8").strip()


def home_guidance(selection):
    """The reporting rules and the family profile, as the Home system prompt carries them."""
    return REPORTING_GUIDANCE + "\n\n" + _profile(family_of(selection))


def home_prompt(base, selection):
    """The Home system prompt: the identity, then home_guidance."""
    return base + "\n\n" + home_guidance(selection)


def short_turn_note(selection, steps):
    """Per-turn text: it depends on the turn's step budget, so it cannot live in the prompt."""
    if steps > SHORT_TURN_STEPS or family_of(selection) not in SHORT_TURN_FAMILIES:
        return ""
    return AGENT.joinpath("bounded_turn.md").read_text(encoding="utf-8").strip()
