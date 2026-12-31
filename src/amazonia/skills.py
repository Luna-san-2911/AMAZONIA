"""Read-only packaged skill library and user plotting preferences."""
from importlib.resources import files

from .storage import Store, ident, Blocked

AGENT = files("amazonia").joinpath("agent")

# Historical receipt paths now resolve directly to the shipped references.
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
    path = AGENT.joinpath(*relative.removeprefix("agent/").split("/"))
    if not path.is_file():
        raise Blocked("Packaged guidance missing")
    return path.read_text(encoding="utf-8")


def skill(name: str, store=None) -> str:
    return packaged_asset("skill", name)


def code_guidance(store, selected, project, objective):
    """Bind selected skill revisions and scoped behavior to the approved task."""
    from .storage import canonical
    if (not isinstance(selected, list) or len(selected) > 5
            or any(not isinstance(name, str) for name in selected)):
        raise ValueError("Select at most five relevant skills")
    text = "\n\n".join(skill(name, store) for name in selected)
    if "visualization" in selected:
        text += "\nVisualization preferences:\n" + canonical(preferences(store)).decode()
    coding = skill_reference("github-development", "references/coding.md")
    procedure = skill_reference("github-development", "references/engineering.md")
    snapshot = "\n\n".join((coding, procedure, text)).strip()
    if len(snapshot) > 16000 or len(snapshot) + len(objective) > 38000:
        checklist = skill_reference("github-development", "references/engineering-checklist.md")
        snapshot = "\n\n".join((coding, checklist, text)).strip()
    if len(snapshot) > 16000 or len(snapshot) + len(objective) > 38000:
        raise Blocked("Coding guidance exceeds context budget; select fewer skills")
    return snapshot


def freeze_remote_guidance(store, project, steps, context):
    """Pin the exact selected skill and role guidance separately for each code step."""
    result = []
    for original in steps:
        step = dict(original)
        if step.get("agent_guidance"):
            raise Blocked("Do not supply a prebuilt code-step guidance snapshot")
        if step.get("kind") == "code":
            snapshot = code_guidance(store, step.get("agent_skills", []),
                                     project, step["agent_objective"])
            if len(snapshot) > 16000 or len(snapshot) + len(context) + len(step["agent_objective"]) > 38000:
                raise Blocked("Code-step guidance exceeds context budget; select fewer skills")
            step["agent_guidance"] = snapshot
        result.append(step)
    return result


def preferences(store: Store):
    return store.get("preferences", "visualization", {
        "palette_policy": "colorblind-friendly",
        "categorical_palette": "Okabe-Ito",
        "sequential_palette": "viridis",
        "r_theme": None,
        "quantitative_plots": "reproducible code from data",
        "formats": ["pdf", "png"]})


VISUAL_PREFERENCES = frozenset({"categorical_palette", "sequential_palette", "r_theme", "formats",
                                "palette_policy", "quantitative_plots"})


def check_selection(selected):
    """At most five packaged skills per coding task (also run in preflight)."""
    if not isinstance(selected, list) or len(selected) > 5:
        raise ValueError("Select at most five relevant skills")


def set_preferences(store: Store, values: dict):
    if not set(values) <= VISUAL_PREFERENCES:
        raise ValueError("Unknown visualization preference")
    rec = {**preferences(store), **values}
    store.put("preferences", "visualization", rec)
    return rec



def available_skills() -> list[str]:
    """List packaged skills without using an LLM or probing external code."""
    root = AGENT.joinpath("skills")
    return sorted(
        entry.name for entry in root.iterdir()
        if entry.is_dir() and entry.joinpath("SKILL.md").is_file()
    )


def skill_catalog() -> list[str]:
    """Read only the Egin-compatible single-line front matter for discovery."""
    result = []
    for name in available_skills():
        with AGENT.joinpath("skills", name, "SKILL.md").open(encoding="utf-8") as stream:
            if stream.readline().strip() != "---":
                raise Blocked("Missing skill front matter: " + name)
            description = ""
            for line in stream:
                if line.strip() == "---":
                    break
                if line.startswith("description:"):
                    description = line.removeprefix("description:").strip()
            if not description:
                raise Blocked("Missing skill description: " + name)
            result.append(f"{name}: {description}")
    return result


def skill_reference(name: str, reference: str) -> str:
    """Read bundled reference text without traversal or arbitrary vault access."""
    from pathlib import PurePosixPath
    ident(name)
    path = PurePosixPath(reference)
    if (path.is_absolute() or len(path.parts) != 2 or
            path.parts[0] != "references" or
            not path.parts[1].endswith(".md") or
            not path.parts[1].replace("-", "").replace("_", "").replace(".", "").isalnum()):
        raise Blocked("Only a bundled references/<name>.md may be read")
    root = AGENT.joinpath("skills", name)
    if not root.joinpath("SKILL.md").is_file():
        raise Blocked("Unknown packaged skill")
    target = root.joinpath(*path.parts)
    if not target.is_file():
        raise Blocked("Unknown packaged skill reference")
    return target.read_text(encoding="utf-8")
