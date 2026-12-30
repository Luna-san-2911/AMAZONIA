"""Fail when the current Home specs digest is written anywhere in tests/ or scripts/ except its fixture.

The digest moves whenever a Home capability changes. A copy in a test goes stale and then
fails for a reason unrelated to the change, so tests import it from tests/specs_digest.py,
which reads tests/fixtures/home_specs_digest.json. Digests of frozen earlier definitions are
other values and are not checked.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "home_specs_digest.json"
SCANNED = ("tests", "scripts")
SUFFIXES = {".py", ".json", ".md", ".txt", ".toml", ".yml", ".yaml"}
FIX = ("import HOME_SPECS_SHA256 from tests/specs_digest.py instead of writing the digest; "
       "run python scripts/update_specs_digest.py to change the value")


def find(root=ROOT, fixture=FIXTURE):
    """(relative path, line) of each file holding the digest recorded in `fixture`, except the fixture."""
    digest = json.loads(Path(fixture).read_text(encoding="utf-8"))["home_specs_sha256"]
    found = []
    for top in SCANNED:
        for path in sorted((Path(root) / top).rglob("*")):
            if path.suffix not in SUFFIXES or not path.is_file() or path.resolve() == Path(fixture).resolve():
                continue
            for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if digest in line:
                    found.append((path.relative_to(root).as_posix(), number))
    return found


def main(root=ROOT, fixture=FIXTURE):
    found = find(root, fixture)
    for name, number in found:
        print(f"{name}:{number}: the current Home specs digest is written here: {FIX}", file=sys.stderr)
    if not found:
        print("digest literals: none outside the fixture")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
