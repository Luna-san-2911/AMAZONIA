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
