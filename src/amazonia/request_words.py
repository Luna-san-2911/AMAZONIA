"""Keyword tests for what a user message asks for: registration, learning and keeping notes.

These are a conservative keyword heuristic, not intent understanding. They fail closed:
no matching words means the gated action is refused and the model must suggest it instead.
The action folders name the test they use in `requested_by`.
"""
from __future__ import annotations

import re

_NOUN = r"(projects?|repos?|repositor(?:y|ies)|remotes?|workspaces?|folders?|dirs?|directory|directories" \
        r"|proyectos?|repositorios?|carpetas?|directorios?)"
_ADD = re.compile(r"\b(add|create|track|onboard|import|set ?up|agrega\w*|a[ñn]ade\w*|crea\w*)\s+(\S+\s+){0,2}"
                  + _NOUN + r"\b")
_REGISTER_FORMS = ("register", "registered", "registering", "registration", "registrar", "registra",
                   "registre", "registralo", "regístralo", "registro")
_LEARN = re.compile(r"\b(learn\w*|remember\w*|aprend\w*|recuerd\w*|keep (it |this |that )?in mind"
                    r"|save (it |this |that )?as an? (rule|skill|lesson|instinct)"
                    r"|update (yourself|your (skills?|instincts?|rules?)))\b")
_KEEP = re.compile(r"\b(remember\w*|keep (it |this |that )?in mind|note (this|that|it) down|recuerda\w*)\b")


def _near(word, target):
    """Edit distance of at most 1 (one substitution, insertion or deletion)."""
    if abs(len(word) - len(target)) > 1:
        return False
    i = j = edits = 0
    while i < len(word) and j < len(target):
        if word[i] == target[j]:
            i, j = i + 1, j + 1
            continue
        edits += 1
        if edits > 1:
            return False
        if len(word) > len(target):
            i += 1
        elif len(word) < len(target):
            j += 1
        else:
            i, j = i + 1, j + 1
    return edits + (len(word) - i) + (len(target) - j) <= 1


def asks_to_register(folded: str) -> bool:
    words = re.findall(r"\w+", folded)
    if any(w.startswith("reg") and w != "registry" and any(_near(w, t) for t in _REGISTER_FORMS)
           for w in words):
        return True
    return bool(_ADD.search(folded))


def asks_to_learn(folded: str) -> bool:
    return bool(_LEARN.search(folded))


def asks_to_keep(folded: str) -> bool:
    return bool(_KEEP.search(folded))
