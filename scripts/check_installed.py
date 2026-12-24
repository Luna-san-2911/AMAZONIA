"""Run with the clean environment's python -I after installing a release archive."""
from importlib.resources import files
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import amazonia
from amazonia.actions import Actions
from amazonia.core_tools import create_tools
from amazonia.egin_bridge import Capabilities
from amazonia.home import Home
from amazonia.skills import skill_catalog, skill_reference
from amazonia.storage import Store


def main():
    if not sys.flags.isolated or not Path(amazonia.__file__).resolve().is_relative_to(Path(sys.prefix).resolve()):
        raise RuntimeError("Use the isolated interpreter containing the installed package")
    for name in ("index.html", "hub.css", "hub.js"):
        if not files("amazonia").joinpath("hub_ui", name).read_bytes():
            raise RuntimeError("Missing Hub asset " + name)
    if not skill_catalog():
        raise RuntimeError("Empty skill catalog")
    for skill, reference in (("github-development", "engineering"), ("project-memory", "recall"),
                             ("scientific-research", "claims")):
        if not skill_reference(skill, "references/" + reference + ".md").strip():
            raise RuntimeError("Empty reference for " + skill)
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        home = Home(root / "state", root / "vault")
        tools = create_tools(home, Actions(home), "smoke")
        if len(Capabilities(tools).specs) != 8:
            raise RuntimeError("Unexpected Home tool count")
        proposal = Actions(home).propose("remember", {"project": "demo", "text": "fixture"}, "smoke")
        reopened = Store(root / "state").get("proposals", proposal["id"])
        if reopened["status"] != "pending" or reopened["fingerprint"] != proposal["fingerprint"]:
            raise RuntimeError("Pending approval changed on reopen")
    print("Installed Home, skills, Hub and pending approval checks passed")


if __name__ == "__main__":
    main()
