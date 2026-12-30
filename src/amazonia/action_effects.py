"""The effect class of every approved action: internal data, not a binding input.

The table is derived from the `effect_class` and `never_auto` fields of the folders in
`action_defs` (through action_registry) and documented in docs/ACTIONS.md, which
`python -m amazonia.action_registry --check` keeps current. A folder with no valid class
fails to load. Floor classes always ask the owner, whatever grants exist.
"""
from __future__ import annotations

from .action_defs.definition import CLASSES, FLOOR
from .action_names import ACTION_NAMES
from .action_registry import registry

EFFECT_CLASS: dict[str, str] = registry().effect_class
# Actions in non-floor classes that a grant never auto-runs; they keep the terminal y/N. The
# reason for each entry is its value.
NEVER_AUTO: dict[str, str] = registry().never_auto


def effect_class(action: str) -> str | None:
    """The effect class of an action name, or None for an unknown name."""
    return EFFECT_CLASS.get(action)


def is_floor(action: str) -> bool:
    """True if the action always asks the owner; unknown names count as floor."""
    cls = EFFECT_CLASS.get(action)
    return cls is None or cls in FLOOR


def table_digest() -> str:
    """Digest of the effect table, floor and NEVER_AUTO; a grant made under another table is stale."""
    from .storage import digest
    return digest([sorted(EFFECT_CLASS.items()), sorted(FLOOR), sorted(NEVER_AUTO)])


def render() -> str:
    """The table grouped by class, floor classes marked."""
    lines = []
    for cls in CLASSES:
        names = sorted(a for a in ACTION_NAMES if EFFECT_CLASS.get(a) == cls)
        mark = "  [floor: always asks]" if cls in FLOOR else ""
        lines.append(f"{cls}{mark}")
        lines.extend(f"  {name}" for name in names)
    untagged = sorted(set(ACTION_NAMES) - set(EFFECT_CLASS))
    if untagged:
        lines.append("untagged")
        lines.extend(f"  {name}" for name in untagged)
    return "\n".join(lines)


def add_parsers(sub) -> None:
    actions = sub.add_parser("actions", help="Show approved actions; --effects groups them by effect class")
    actions.add_argument("--effects", action="store_true", help="Show the effect class of every action")


def cli(args) -> int:
    print(render() if args.effects else "\n".join(ACTION_NAMES))
    return 0
