"""Read-only access to the single packaged agent definition."""
from importlib.resources import files

from .storage import Blocked, ident


AGENT = files("amazonia").joinpath("agent")

# Historical record keys identify reviewed overlays and signed worktree receipts.
# Their targets are now ordinary skill references in the canonical definition.
_ROLE_REFERENCES = {
    "core": "project-memory/references/recall.md",
    "code": "github-development/references/coding.md",
    "scout": "scientific-research/references/review.md",
}


def asset_path(kind: str, name: str) -> str:
    name = ident(name)
    if kind == "role" and name in _ROLE_REFERENCES:
        return "src/amazonia/agent/skills/" + _ROLE_REFERENCES[name]
    if kind == "skill" and AGENT.joinpath("skills", name, "SKILL.md").is_file():
        return "src/amazonia/agent/skills/" + name + "/SKILL.md"
    raise Blocked("Unknown packaged skill or role")


def packaged_asset(kind: str, name: str) -> str:
    relative = asset_path(kind, name).removeprefix("src/amazonia/")
    path = files("amazonia").joinpath(*relative.split("/"))
    if not path.is_file():
        raise Blocked("Packaged guidance missing")
    return path.read_text(encoding="utf-8")


def effective_asset(store, kind: str, name: str) -> str:
    baseline = packaged_asset(kind, name)
    if store is None:
        return baseline
    from .skill_overlays import effective_asset as overlay
    return overlay(store, kind, name, baseline)
