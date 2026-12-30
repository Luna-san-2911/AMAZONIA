"""Pin the Egin release assets of one tag into src/amazonia/egin_prebuilt.py.

Step two of the release (docs/DEPLOYMENT.md, "Prebuilt Egin binaries"): after the
egin-binaries workflow has uploaded the assets of TAG, download them with `gh`, verify each
one's build-provenance attestation (`gh attestation verify --repo`), check it against the
.sha256 file the workflow printed (this detects corruption only; the attestation is what
ties the bytes to this repository's workflow) and write the PINS table.

    python scripts/pin_egin_binaries.py v0.38.0 [--repo OWNER/NAME] [--check]
"""
import argparse
import hashlib
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "src" / "amazonia" / "egin_prebuilt.py"
CLI_DESCRIPTION = "Pin the Egin release assets of one tag into src/amazonia/egin_prebuilt.py (R38 P4.5)."
TRIPLES = ("x86_64-unknown-linux-gnu", "x86_64-pc-windows-msvc")
BLOCK = re.compile(r"# BEGIN PINS.*?\n# END PINS\n", re.S)


def revision():
    source = (ROOT / "src" / "amazonia" / "egin_runtime.py").read_text(encoding="utf-8")
    return re.search(r'^EGIN_REVISION = "([0-9a-f]{40})"', source, re.M).group(1)


def table(repo, tag, folder, rev):
    pins = {}
    for triple in TRIPLES:
        name = "egin-%s-%s%s" % (rev[:12], triple, ".exe" if "windows" in triple else "")
        path, receipt = folder / name, folder / (name + ".sha256")
        if not path.is_file() or not receipt.is_file():
            sys.exit("missing release asset " + name)
        # Provenance: the bytes were built by this repository's egin-binaries workflow.
        subprocess.run(["gh", "attestation", "verify", str(path), "--repo", repo,
                        "--signer-workflow", repo + "/.github/workflows/egin-binaries.yml"],
                       check=True)
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        printed = receipt.read_text(encoding="utf-8").split()[0]
        if sha != printed:
            sys.exit("%s: sha256 %s differs from the workflow's %s" % (name, sha, printed))
        url = "https://github.com/%s/releases/download/%s/%s" % (repo, tag, name)
        pins[(rev, triple)] = {"url": url, "sha256": sha}
        print(sha + "  " + name)
    return pins


def render(pins):
    lines = ["# BEGIN PINS (written by scripts/pin_egin_binaries.py)",
             "PINS: dict[tuple[str, str], dict[str, str]] = {"]
    for (rev, triple), entry in sorted(pins.items()):
        lines += ["    (%r, %r): {" % (rev, triple),
                  "        \"url\": %r," % entry["url"],
                  "        \"sha256\": %r," % entry["sha256"], "    },"]
    return "\n".join(lines + ["}", "# END PINS", ""]).replace("'", '"')


def main():
    parser = argparse.ArgumentParser(description=CLI_DESCRIPTION)
    parser.add_argument("tag")
    parser.add_argument("--repo", default="Luna-san-2911/AMAZONIA")
    parser.add_argument("--check", action="store_true", help="Verify only; do not write")
    args = parser.parse_args()
    rev = revision()
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["gh", "release", "download", args.tag, "-R", args.repo,
                        "-p", "egin-" + rev[:12] + "-*", "-D", tmp], check=True)
        pins = table(args.repo, args.tag, Path(tmp), rev)
    source = MODULE.read_text(encoding="utf-8")
    if len(BLOCK.findall(source)) != 1:
        sys.exit("PINS markers not found exactly once in " + str(MODULE))
    updated = BLOCK.sub(lambda _: render(pins), source)
    if args.check:
        print("table up to date" if updated == source else "table would change")
        return int(updated != source)
    MODULE.write_text(updated, encoding="utf-8", newline="\n")
    print("wrote", MODULE)
    return 0


if __name__ == "__main__":
    sys.exit(main())
