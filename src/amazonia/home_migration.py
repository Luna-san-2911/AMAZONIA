"""Known previous Home definitions, and the migration of checkpoints saved under them (R38 P3.5).

A Home checkpoint's binding is digest([*identity, instructions, specs]), where identity is
the Egin revision, the binary digest, the selection and the settings. A release that changes
the Home instructions or tool specs would strand every saved chat, so each previous
(prompt, specs) pair is listed in DEFINITIONS with its specs frozen in agent/previous/.

A checkpoint migrates only when its stored binding is reproduced exactly by one listed pair
under the current identity (same binary, selection and settings), its status is one the row
allows and no step is in flight. Then the system message gets the current instructions with
its original Environment section, the binding is replaced and the old one is kept in
`previous_definition`. The conversation history is not rewritten. Anything else is refused;
`amazonia sessions --archive` (session_archive) moves it aside.

Changing the Home instructions (instructions.md, REPORTING_GUIDANCE, a profile) or the Home
specs (a capability, its docstring or parameters, or an action name in action_names) is
binding-breaking: freeze the old specs here, add a row, and test it on checkpoints generated
by the previous release (tests/fixtures/r38_p35_generate.py).
"""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass

from .skill_assets import AGENT
from .storage import Blocked, digest

# sha256(prompt + "\n") of each previous Home prompt, as the system message carries it.
PR33_HOME_PROMPT_SHA256 = "c2c040cb68d111452745d749eaf40cc906edb4f85bcfb345072240bf83c60202"
R36_HOME_PROMPT_SHA256 = "f4ab6c42e1cd66c7567eb3118c2743c7b367397af2ce21208d3bb2dfd3b174b0"
# R37: instructions.md alone, for every model (its guidance rode on each user message).
R37_HOME_PROMPT_SHA256 = "6de103879ed659fd8a8d03642cbb9499f50fbd19f5b898b523ce6fb2b06dfba6"
# The Home specs of PR #33 (def6b7b), R36 (746ccda) and R37 (61a2ebf): identical, one copy.
SPECS_FC5AB395 = ("home_specs_fc5ab395.json",
                  "fc5ab395e2541a5ab1aa2e17e1d76a53a20a1094c8af7a56faf54737b020c1ab")
# R39 (536bd42): the Home prompt differs per model family (model_profiles), so one sha256 per family.
# The specs are the R39 ones, frozen before R40 added literature_search_plan to the action enum.
R39_HOME_PROMPT_SHA256 = (
    "f1f49e574d2c6c6cb3832e58c2f208d341fd2155ca95a32c945fb0f3bd900f69",  # generic
    "d2824d797b4cbc24f4298afa22b3ce9e161968efa70624157da22a62d30b4754",  # nemotron
)
SPECS_49B2FC4C = ("home_specs_49b2fc4c.json",
                  "49b2fc4ce6217fcbe939ec267e7cc6bbb9033f8d414c1fca336533668d0981c9")
MARKER = "\n\n# Environment\n"


@dataclass(frozen=True)
class Definition:
    release: str
    prompt_sha256: str | tuple  # one sha256, or one per model family
    specs: tuple  # (file in agent/previous, digest of its contents)
    statuses: frozenset  # checkpoint statuses that may migrate


DEFINITIONS = (
    Definition("R39", R39_HOME_PROMPT_SHA256, SPECS_49B2FC4C, frozenset({"done", "running"})),
    Definition("R37", R37_HOME_PROMPT_SHA256, SPECS_FC5AB395, frozenset({"done", "running"})),
    Definition("R36", R36_HOME_PROMPT_SHA256, SPECS_FC5AB395, frozenset({"done", "running"})),
    # PR #33 chats migrated only when settled; that rule is kept.
    Definition("PR33", PR33_HOME_PROMPT_SHA256, SPECS_FC5AB395, frozenset({"done"})),
)
# Migration states (session_status) that `amazonia sessions --archive` may move aside.
ARCHIVABLE = frozenset({"in_flight", "in_flight_uncertain", "not_migratable", "unknown_definition",
                        "unreadable", "archive_pending"})


def frozen_specs(entry):
    """The packaged specs of one DEFINITIONS row; a changed or missing file is Blocked."""
    name, expected = entry
    path = AGENT.joinpath("previous", name)
    if not path.is_file():
        raise Blocked("Packaged previous Home specs missing: " + name)
    try:
        specs = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # unreadable, undecodable or not JSON
        raise Blocked("Packaged previous Home specs unreadable: " + name) from None
    if digest(specs) != expected:
        raise Blocked("Packaged previous Home specs changed: " + name)
    return specs


def _system(state):
    """(old prompt + "\\n", system message, Environment section) or None."""
    messages = state.get("messages")
    if not isinstance(messages, list) or not messages or not isinstance(messages[0], dict):
        return None
    first = messages[0]
    if first.get("role") != "system" or not isinstance(first.get("content"), str):
        return None
    prompt, separator, environment = first["content"].partition(MARKER)
    if not separator:
        return None
    return prompt.replace("\r\n", "\n") + "\n", first, environment


def previous_definition(state, identity):
    """The DEFINITIONS row whose prompt and specs reproduce the stored binding, else None."""
    system = _system(state) if isinstance(state, dict) else None
    if system is None:
        return None
    old = system[0]
    sha = hashlib.sha256(old.encode()).hexdigest()
    for row in DEFINITIONS:
        shas = (row.prompt_sha256,) if isinstance(row.prompt_sha256, str) else row.prompt_sha256
        if sha not in shas:
            continue
        specs = frozen_specs(row.specs)
        # Earlier releases bound the prompt with or without its final newline.
        if state.get("binding") in (digest([*identity, old, specs]),
                                    digest([*identity, old.rstrip("\n"), specs])):
            return row
    return None


def status(state, identity, binding):
    """How a Home checkpoint stands against the current binding; reads only.

    in_flight (checked first, also under the current binding): a step may have had an effect,
    never migrated. current / migrated: runs as is. migratable: the next turn migrates it. not_migratable: a known definition whose status
    the row does not allow. unknown_definition: no known definition reproduces the binding.
    """
    if not isinstance(state, dict) or not state:
        return "not_started"
    if state.get("inflight"):
        return "in_flight"
    if state.get("binding") == binding:
        return "migrated" if state.get("previous_definition") else "current"
    row = previous_definition(state, identity)
    if row is None:
        return "unknown_definition"
    return "migratable" if state.get("status") in row.statuses else "not_migratable"


def upgrade(state, identity, instructions, binding):
    """Migrate `state` in place when status() says migratable; return True if it did."""
    if state.get("inflight") or not isinstance(state.get("messages"), list):
        return False
    row = previous_definition(state, identity)
    if row is None or state.get("status") not in row.statuses:
        return False
    _, first, environment = _system(state)
    record = {"binding": state["binding"], "system_message": first, "release": row.release,
              "migrated_at": time.time()}
    if "previous_definition" in state:
        record["previous"] = state["previous_definition"]
    state["previous_definition"] = record
    state["messages"][0] = {**first, "content": instructions + MARKER + environment}
    state["binding"] = binding
    return True
