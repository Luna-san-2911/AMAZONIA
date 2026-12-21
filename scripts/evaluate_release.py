"""Run in an isolated wheel environment with an existing verified Egin installation."""
import argparse
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory

from amazonia.egin_runtime import verified_binary
from amazonia.home import Home
from amazonia.storage import Store


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model")
    parser.add_argument("--allow-external", action="store_true", required=True)
    args = parser.parse_args()
    scripts = Path(__file__).resolve().parent
    runpy.run_path(str(scripts / "check_installed.py"))["main"]()
    installed = Store(Path.home() / ".amazonia")
    verified_binary(installed)
    with TemporaryDirectory(prefix="amazonia-release-") as directory:
        root = Path(directory)
        state = root / "state"
        home = Home(state, root / "vault")
        home.store.put("runtime", "vault", {"path": str(root / "vault")})
        home.store.put("runtime", "egin", installed.get("runtime", "egin"))
        command = [sys.executable, "-Im", "amazonia.cli", "install", "--state", str(state)]
        subprocess.run(command, cwd=root, check=True, timeout=900)
        identity = home.store.get("runtime", "installation")
        if not identity or home.store.get("runtime", "installation_check")["status"] != "verified":
            raise RuntimeError("Home installation incomplete")
        checks = runpy.run_path(str(scripts / "evaluate_claims.py"))["exercise"](home, args.model)
        subprocess.run(command, cwd=root, check=True, timeout=900)
        checks["reinstall"] = identity == home.store.get("runtime", "installation")
        checks["health"] = home.store.get("runtime", "installation_check")["status"] == "verified"
        reopen = """
import sys
from pathlib import Path
from amazonia.claim_reviews import lookup, recent
from amazonia.storage import Store
store = Store(Path(sys.argv[1]))
for dossier, expected in [('sample', 'stale'), ('conflict', 'current')]:
    item, = recent(store, 'demo', dossier)
    row = lookup(store, 'demo', item['review_id'])
    if row['trace_status'] != expected or row['scientifically_validated'] is not False:
        raise SystemExit(1)
"""
        checks["restart"] = subprocess.run([sys.executable, "-I", "-c", reopen, str(state)],
                                           cwd=root, timeout=60).returncode == 0
    for name, passed in checks.items():
        print(name, "pass" if passed else "fail")
    print(f"{sum(checks.values())}/{len(checks)} checks")
    return int(not all(checks.values()))


if __name__ == "__main__":
    raise SystemExit(main())
