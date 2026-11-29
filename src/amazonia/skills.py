"""Small versioned packaged skill library and user plotting preferences."""
from importlib.resources import files
from .storage import Store, ident, Blocked


def skill(name: str) -> str:
    path = files("amazonia").joinpath("skills", ident(name), "SKILL.md")
    if not path.is_file():
        raise Blocked("Unknown packaged skill")
    return path.read_text(encoding="utf-8")


def preferences(store: Store):
    return store.get("preferences", "visualization", {
        "palette_policy": "colorblind-friendly",
        "categorical_palette": "Okabe-Ito",
        "sequential_palette": "viridis",
        "r_theme": None,
        "quantitative_plots": "reproducible code from data",
        "formats": ["pdf", "png"]})


def set_preferences(store: Store, values: dict):
    allowed = {"categorical_palette", "sequential_palette", "r_theme", "formats",
               "palette_policy", "quantitative_plots"}
    if not set(values) <= allowed:
        raise ValueError("Unknown visualization preference")
    rec = {**preferences(store), **values}
    store.put("preferences", "visualization", rec)
    return rec



def available_skills() -> list[str]:
    """List packaged skills without using an LLM or probing external code."""
    root = files("amazonia").joinpath("skills")
    return sorted(
        entry.name for entry in root.iterdir()
        if entry.is_dir() and entry.joinpath("SKILL.md").is_file()
    )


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
    root = files("amazonia").joinpath("skills", name)
    target = root.joinpath(*path.parts)
    if not target.is_file():
        raise Blocked("Unknown packaged skill reference")
    return target.read_text(encoding="utf-8")
