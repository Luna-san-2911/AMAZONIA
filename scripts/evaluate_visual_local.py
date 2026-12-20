"""Run one reproducible visual review against an installed local Ollama model."""
from __future__ import annotations

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from PIL import Image

from amazonia.actions import Actions
from amazonia.home import Home
from amazonia.storage import Blocked, Store


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", help="Installed local Ollama tag, such as qwen3.5:4b")
    parser.add_argument("--state", type=Path, default=Path.home() / ".amazonia")
    args = parser.parse_args()
    tag = args.model.partition(":")[2].casefold()
    if not tag or tag == "cloud" or tag.endswith("-cloud") or "/" in args.model:
        parser.error("Use an installed local Ollama model tag")
    runtime = Store(args.state).get("runtime", "egin")
    if not runtime:
        parser.error("Install the pinned Egin runtime before running this fixture")
    with TemporaryDirectory(prefix="amazonia-visual-fixture-") as directory:
        root = Path(directory)
        home = Home(root / "state", root / "vault")
        home.store.put("runtime", "egin", runtime)
        workspace = root / "synthetic"
        workspace.mkdir()
        home.store.put("projects", "fixture", {"id": "fixture", "path": str(workspace)})
        image = Image.new("RGB", (96, 72), "white")
        image.paste("black", (18, 14, 76, 53))
        image.save(workspace / "shape.png")
        actions = Actions(home)
        rec = actions.propose("visual_review", {
            "project": "fixture", "path": "shape.png", "model": "ollama-local:" + args.model,
            "question": "Is the dark shape a rectangle or a circle? Reply with exactly one word.",
        }, "visual-fixture")
        started = monotonic()
        try:
            result = actions.execute(rec["id"], "visual-fixture", rec["fingerprint"])
        except Blocked as exc:
            print(f"ERROR  {args.model}  [{monotonic() - started:.1f}s]  {exc}")
            return 1
    answer = result["review"].strip().strip("`*_.! ").casefold()
    passed = answer == "rectangle"
    print(f"{'PASS' if passed else 'FAIL'}  {args.model}  [{monotonic() - started:.1f}s]  response={answer!r}")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
