"""Compute the Home specs digest and keep tests/fixtures/home_specs_digest.json equal to it.

The Egin binding digest covers the Home tool specs, so a change to a capability's name,
docstring, signature or action list moves it and strands saved checkpoints unless a
migration row is added. This is the one command that records the new value; every test
that pins the digest reads the fixture.

    python scripts/update_specs_digest.py           rewrite the fixture
    python scripts/update_specs_digest.py --check   exit 1 when the fixture is stale
"""
import argparse
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "home_specs_digest.json"
KEY = "home_specs_sha256"
FIX = "run python scripts/update_specs_digest.py"


def home_specs(root=ROOT):
    """Build the Home capability specs the way the runtime does."""
    sys.path.insert(0, str(root / "src"))
    from amazonia.actions import Actions
    from amazonia.core_tools import create_tools
    from amazonia.egin_bridge import Capabilities
    from amazonia.home import Home
    with tempfile.TemporaryDirectory() as scratch:
        home = Home(Path(scratch) / "state", Path(scratch) / "vault", remote_factory=lambda host: None)
        try:
            return Capabilities(create_tools(home, Actions(home), "binding")).specs
        finally:
            home.ssh_sessions.close()


def compute():
    specs = home_specs()
    from amazonia.storage import digest
    return digest(specs)


def require_frozen(recorded_digest, current):
    if recorded_digest == current:
        return
    from amazonia.home_migration import DEFINITIONS, frozen_specs
    from amazonia.storage import Blocked
    for row in DEFINITIONS:
        if row.specs[1] == recorded_digest:
            try:
                frozen_specs(row.specs)
            except Blocked as exc:
                raise ValueError(str(exc)) from exc
            return
    raise ValueError(f"{recorded_digest} needs frozen Home specs and a DEFINITIONS row. "
                     "Run python scripts/freeze_definition.py from the revision with that binding, "
                     "or use --base REVISION.")


def recorded(path=FIXTURE):
    return json.loads(Path(path).read_text(encoding="utf-8")).get(KEY)


def main(argv=None, fixture=FIXTURE, current=None):
    """Rewrite the fixture, or with --check compare it; `current` replaces the computed digest."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--check", action="store_true", help="fail when the fixture is stale")
    args = parser.parse_args(argv)
    now = current or compute()
    if args.check:
        if recorded(fixture) != now:
            print(f"The Home specs digest is {now} but {Path(fixture).name} records {recorded(fixture)}: {FIX}",
                  file=sys.stderr)
            return 1
        print(f"specs digest {now}: up to date")
        return 0
    if Path(fixture).is_file():
        try:
            require_frozen(recorded(fixture), now)
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 1
    Path(fixture).write_text(json.dumps({KEY: now}, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {now} to {Path(fixture).name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
