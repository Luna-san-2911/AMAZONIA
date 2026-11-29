"""Versioned, approval-bound scientific software recipes, separate from Home.

Manager commands are explicit argv, never implicit shell evaluation. Package
installation runs third-party code; approval and site policy are mandatory.
Receipts describe technical tests, not scientific acceptance or OS isolation.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import time
from pathlib import Path

from .process import run
from .storage import Blocked, Store, checksum, digest, write_json

_PACKAGE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*=[a-zA-Z0-9][a-zA-Z0-9_.+-]*")
_IMAGE = re.compile(r"docker://[a-z0-9][a-z0-9./:_-]*@sha256:[0-9a-f]{64}")
_ENV_KEYS = {"PATH", "HOME", "USER", "LOGNAME", "LANG", "TMPDIR", "TMP", "TEMP",
             "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "USERPROFILE",
             "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "CONDA_PKGS_DIRS"}

def starter_recipes():
    """Suggested version constraints; resolve and test on the actual host."""
    return {
        "genomics": {"backend": "conda",
            "packages": ["samtools=1.21", "bcftools=1.21", "htslib=1.21",
                         "bedtools=2.31.1", "plink=1.90b6.21"],
            "tests": [["samtools", "--version"], ["bcftools", "--version"],
                      ["bgzip", "--version"], ["tabix", "--version"],
                      ["bedtools", "--version"], ["plink", "--version"]],
            "timeout": 1800},
        "plotting": {"backend": "conda",
            "packages": ["r-base=4.4", "r-ggplot2=3.5.1"],
            "tests": [["Rscript", "--vanilla", "-e",
                       "library(ggplot2); print(packageVersion('ggplot2')); stopifnot(inherits(ggplot(mtcars, aes(mpg, wt)) + geom_point(), 'ggplot'))"]],
            "timeout": 1800}
    }

def normalize(recipe: dict) -> dict:
    if not isinstance(recipe, dict) or not set(recipe) <= {"backend", "packages", "image", "tests", "timeout"}:
        raise ValueError("Invalid software recipe fields")
    backend = recipe.get("backend")
    timeout = recipe.get("timeout", 1800)
    if type(timeout) is not int or not 60 <= timeout <= 7200:
        raise ValueError("Installation walltime must be 60–7200 seconds")
    tests = recipe.get("tests")
    if not isinstance(tests, list) or not 1 <= len(tests) <= 20:
        raise ValueError("Provide 1–20 reviewed smoke tests")
    for argv in tests:
        if (not isinstance(argv, list) or not 1 <= len(argv) <= 32
                or any(not isinstance(x, str) or not x or len(x) > 4000 or "\0" in x for x in argv)
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.+-]*", argv[0])):
            raise ValueError("Each smoke test requires a bare executable and bounded argv")
    out = {"backend": backend, "tests": tests, "timeout": timeout}
    if backend == "conda":
        packages = recipe.get("packages")
        if ("image" in recipe or not isinstance(packages, list) or not 1 <= len(packages) <= 50
                or any(not isinstance(x, str) or not _PACKAGE.fullmatch(x) for x in packages)):
            raise ValueError("Use explicit Conda name=version constraints; no URLs or flags")
        if len({x.split("=")[0].lower() for x in packages}) != len(packages):
            raise ValueError("Duplicate package constraints")
        out["packages"] = sorted(packages)
    elif backend == "sif":
        image = recipe.get("image")
        if "packages" in recipe or not isinstance(image, str) or not _IMAGE.fullmatch(image):
            raise ValueError("SIF recipe requires docker://registry/image@sha256:<digest>")
        out["image"] = image
    else:
        raise ValueError("Supported backends: conda, sif")
    return out

def recipe_id(recipe: dict) -> str:
    return "env-" + digest(normalize(recipe))[:40]

def inventory(store: Store) -> list:
    """Metadata only; does not claim current functional validation."""
    return store.items("software_environments")

def install(store: Store, recipe: dict, *, runner=run, which=shutil.which) -> dict:
    spec = normalize(recipe)
    key = recipe_id(spec)
    root = store.root / "software" / key
    deadline = time.monotonic() + spec["timeout"]
    env = {k: v for k, v in os.environ.items() if k in _ENV_KEYS or k.startswith("LC_")}
    # Do not forward model API keys, cloud credentials, user shell or arbitrary
    # loader variables to installers/tests. This is not a security sandbox.
    def command(argv, *, limit=2_000_000):
        remaining = int(deadline - time.monotonic())
        if remaining < 1:
            raise Blocked("Approved installation walltime exhausted")
        r = runner(argv, cwd=root, env=env, timeout=remaining, limit=limit)
        if r.code:
            # Keep bounded diagnostic evidence on disk rather than in prompts.
            write_json(root / "failure.json", {"exit_code": r.code,
                       "stdout": r.stdout[-12000:], "stderr": r.stderr[-12000:]})
            raise Blocked("Software command failed; inspect local failure.json and reconcile")
        return r.stdout
    with store.transaction(key):
        old = store.get("software_environments", key)
        if old and (old.get("recipe") != spec or old.get("status") != "validated"):
            raise Blocked("Incomplete or mismatched installation; reconcile before retry")
        if not old and root.exists():
            raise Blocked("Unregistered software directory; reconcile before retry")
        if not old:
            root.mkdir(parents=True, mode=0o700)
            store.put("software_environments", key, {"id": key, "recipe": spec,
                      "status": "installing", "directory": str(root)})
        elif not root.is_dir():
            raise Blocked("Recorded environment is missing")
        try:
            if spec["backend"] == "conda":
                manager = which("conda") or which("mamba") or which("micromamba")
                if not manager:
                    raise Blocked("No approved Conda-compatible executable on PATH")
                prefix = root / "prefix"
                if not old:
                    command([manager, "create", "--yes", "--prefix", str(prefix),
                             "--override-channels", "--strict-channel-priority",
                             "-c", "conda-forge", "-c", "bioconda", *spec["packages"]])
                manifest = command([manager, "list", "--prefix", str(prefix), "--explicit"])
                if "@EXPLICIT" not in manifest:
                    raise Blocked("Package manager did not return an explicit resolved manifest")
                fingerprint = digest(manifest)
                # Preserve exact package URLs locally; not returned to the model.
                from .storage import atomic_bytes
                if not old:
                    atomic_bytes(root / "packages.lock", manifest.encode("utf-8"))
                invocation = [manager, "run", "--prefix", str(prefix)]
            else:
                manager = which("apptainer") or which("singularity")
                if not manager:
                    raise Blocked("No Apptainer/Singularity executable on PATH")
                image = root / "image.sif"
                if not old:
                    command([manager, "pull", str(image), spec["image"]])
                fingerprint = checksum(image)
                invocation = [manager, "exec", "--cleanenv", str(image)]
            if old and old.get("resolved_fingerprint") != fingerprint:
                raise Blocked("Managed environment changed; do not reuse")
            evidence = []
            for test in spec["tests"]:
                output = command([*invocation, *test])
                evidence.append({"argv": test, "stdout_sha256": digest(output), "exit_code": 0})
            rec = {"id": key, "status": "validated", "recipe": spec,
                   "directory": str(root), "invocation": invocation,
                   "resolved_fingerprint": fingerprint, "tests": evidence,
                   "validated_at": time.time(), "scientifically_validated": False}
            store.put("software_environments", key, rec)
            return rec
        except Exception:
            store.put("software_environments", key, {"id": key, "recipe": spec,
                      "status": "needs_reconciliation", "directory": str(root)})
            raise


def validated_invocation(store: Store, key: str, *, runner=run) -> list[str]:
    """Revalidate a registered environment before binding a command step.

    The launcher is reconstructed; a mutable, user-provided invocation is
    never trusted as proof of a validated environment.
    """
    if not re.fullmatch(r"env-[0-9a-f]{40}", key):
        raise Blocked("Invalid managed environment identifier")
    rec = store.get("software_environments", key)
    if (not rec or rec.get("status") != "validated"
            or recipe_id(rec.get("recipe", {})) != key):
        raise Blocked("Software environment is missing or not validated")
    root = store.root / "software" / key
    if rec.get("directory") != str(root) or not root.is_dir() or root.is_symlink():
        raise Blocked("Managed environment directory has changed")
    spec = normalize(rec["recipe"])
    if spec["backend"] == "conda":
        prefix = root / "prefix"
        lockfile = root / "packages.lock"
        if (prefix.is_symlink() or not prefix.is_dir() or lockfile.is_symlink()
                or not lockfile.is_file()):
            raise Blocked("Managed Conda prefix or resolved lockfile is missing")
        manager = rec.get("invocation", [None])[0]
        if (not isinstance(manager, str) or not Path(manager).is_absolute()
                or not Path(manager).is_file()):
            raise Blocked("Pinned Conda manager executable is unavailable")
        result = runner([manager, "list", "--prefix", str(prefix), "--explicit"],
                        cwd=root, timeout=60, limit=2_000_000)
        if (result.code or result.stdout.encode("utf-8") != lockfile.read_bytes()
                or digest(result.stdout) != rec["resolved_fingerprint"]):
            raise Blocked("Resolved Conda environment differs from validated manifest")
        return [manager, "run", "--prefix", str(prefix)]
    image = root / "image.sif"
    if image.is_symlink() or not image.is_file():
        raise Blocked("Managed SIF image is missing")
    if checksum(image) != rec.get("resolved_fingerprint"):
        raise Blocked("Managed SIF image differs from validated digest")
    manager = rec.get("invocation", [None])[0]
    if (not isinstance(manager, str) or not Path(manager).is_absolute()
            or not Path(manager).is_file()):
        raise Blocked("Pinned container runtime executable is unavailable")
    return [manager, "exec", "--cleanenv", str(image)]

def remote_argv(host, recipe: dict) -> list[str]:
    return [host.python, "-m", "amazonia.software", "--state", host.state,
            "--recipe", json.dumps(normalize(recipe), sort_keys=True)]

def main():
    parser = argparse.ArgumentParser(description="Internal approved compute-node software worker")
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--recipe", required=True)
    args = parser.parse_args()
    from .discovery import compute_only
    from .remote import config_for
    compute_only()
    store = Store(args.state)
    config_for(store)
    result = install(store, json.loads(args.recipe))
    # A regular output file in the campaign attempt is a technical receipt.
    write_json(Path.cwd() / "software-receipt.json", result)
    print(json.dumps(result))

if __name__ == "__main__":
    main()
