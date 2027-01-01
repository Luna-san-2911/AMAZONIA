"""Freeze Home specs and print the migration row for the old prompt and tools.

Run before editing the binding, or use --base REVISION from the new checkout.
Use --check to verify migration coverage. CI supplies the pull request base.
"""
import argparse
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

from update_specs_digest import ROOT, FIXTURE, home_specs, recorded, require_frozen

PREVIOUS = ROOT / "src" / "amazonia" / "agent" / "previous"
FIX = "python scripts/freeze_definition.py"


def snapshot(root):
    specs = home_specs(root)
    from amazonia.model_profiles import FAMILIES, home_prompt
    from amazonia.storage import digest

    agent = root / "src" / "amazonia" / "agent"
    base = agent.joinpath("instructions.md").read_text(encoding="utf-8").strip()
    selections = ["", *(f"ollama-local:{pattern}" for pattern, _ in FAMILIES)]
    prompts = {selection: hashlib.sha256((home_prompt(base, selection) + "\n").encode()).hexdigest()
               for selection in selections}
    return {"sha": digest(specs), "specs": specs, "prompts": prompts}


def at_revision(revision):
    commit = subprocess.check_output(
        ["git", "rev-parse", "--verify", "--end-of-options", revision + "^{commit}"],
        cwd=ROOT, text=True).strip()
    archive = subprocess.check_output(["git", "archive", commit, "src/amazonia"], cwd=ROOT)
    with tempfile.TemporaryDirectory() as scratch, tarfile.open(fileobj=io.BytesIO(archive)) as files:
        files.extractall(scratch, filter="data")
        result = subprocess.check_output([sys.executable, __file__, "--snapshot", scratch],
                                         cwd=ROOT, text=True)
    return json.loads(result)


def freeze(definition, directory, release):
    sha = definition["sha"]
    name = f"home_specs_{sha[:8]}.json"
    path = directory / name
    body = json.dumps(definition["specs"], indent=1, sort_keys=True) + "\n"
    if path.exists() and path.read_text(encoding="utf-8") != body:
        raise ValueError(f"{path} already exists with different contents")
    directory.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    prompts = tuple(dict.fromkeys(definition["prompts"].values()))
    prompt = prompts[0] if len(prompts) == 1 else prompts
    print(f"Wrote {path}. Add this row to home_migration.DEFINITIONS:")
    print(f'Definition({release!r}, {prompt!r}, {(name, sha)!r}, frozenset({{"done", "running"}}))')


def check_transition(old, current, previous, rows):
    if (old["sha"], old["prompts"]) == (current["sha"], current["prompts"]):
        return
    name = f"home_specs_{old['sha'][:8]}.json"
    path = previous / name
    if not path.is_file():
        raise ValueError(f"Missing frozen Home specs {name}")
    from amazonia.storage import digest
    if digest(json.loads(path.read_text(encoding="utf-8"))) != old["sha"]:
        raise ValueError(f"Frozen Home specs {name} differ from the base revision")
    missing = set(old["prompts"].values())
    for row in rows:
        if row.specs == (name, old["sha"]) and {"done", "running"} <= row.statuses:
            missing.difference_update((row.prompt_sha256,) if isinstance(row.prompt_sha256, str)
                                      else row.prompt_sha256)
    if missing:
        raise ValueError(f"home_migration.DEFINITIONS needs a row for {name} and the base prompt hashes "
                         + ", ".join(sorted(missing)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--base", default=os.environ.get("AMAZONIA_DEFINITION_BASE"))
    parser.add_argument("--release", default="RELEASE")
    parser.add_argument("--snapshot", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.snapshot:
        print(json.dumps(snapshot(args.snapshot)))
        return 0
    try:
        if not args.check:
            freeze(at_revision(args.base) if args.base else snapshot(ROOT), PREVIOUS, args.release)
            return 0
        current = snapshot(ROOT)
        from amazonia.home_migration import DEFINITIONS
        if args.base:
            check_transition(at_revision(args.base), current, PREVIOUS, DEFINITIONS)
        require_frozen(recorded(FIXTURE), current["sha"])
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        command = f"{FIX} --base {args.base}" if args.base else FIX
        print(f"{exc}. Freeze the definition with {command} and register its migration row.",
              file=sys.stderr)
        return 1
    print("Home definition migration coverage is up to date")
    return 0


if __name__ == "__main__":
    sys.exit(main())
