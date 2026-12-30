"""Compare the runtime payload of both release archives with the reviewed checkout."""
from hashlib import sha256
from pathlib import Path
import re
import sys
import tarfile
from zipfile import ZipFile


def payload(source):
    package = source / "amazonia"
    paths = list(package.glob("*.py"))
    for folder in sorted(d for d in package.iterdir() if d.is_dir() and d.name != "__pycache__"):
        paths.extend(p for p in folder.rglob("*")
                     if p.is_file() and "__pycache__" not in p.parts)
    expected = {p.relative_to(source).as_posix(): p.read_bytes() for p in paths}
    required = {"egin_runtime.py", "egin_install.py", "egin_bridge.py", "core_tools.py",
                "project_worker.py", "agent/agent.toml", "agent/instructions.md", "agent/profiles/generic.md",
                "action_defs/definition.py", "home_migration.py",
                "hub_ui/index.html", "hub_ui/hub.js", "hub_ui/hub.css",
                "patches/egin-no-runtime-download.patch"}
    # The migration table names the frozen specs that saved Home chats still need.
    migration = expected.get("amazonia/home_migration.py", b"").decode("utf-8")
    required |= {"agent/previous/" + name for name in re.findall(r"home_specs_[0-9a-f]{8}\.json", migration)}
    for name in sorted(required):
        if "amazonia/" + name not in expected:
            raise ValueError("Missing checkout component: " + name)
    if any(n.startswith(("amazonia/skills/", "amazonia/roles/")) or n == "amazonia/pi_managed.mjs"
           for n in expected):
        raise ValueError("Legacy runtime payload")
    return expected


def compare(expected, names, read):
    if len(names) != len(set(names)):
        raise ValueError("Duplicate archive entry")
    missing = expected.keys() - set(names)
    extra = set(names) - expected.keys()
    if missing or extra:
        raise ValueError(f"Payload mismatch: missing={sorted(missing)}, extra={sorted(extra)}")
    for name, data in expected.items():
        if read(name) != data:
            raise ValueError("Changed archive entry: " + name)


def main(directory):
    expected = payload(Path(__file__).resolve().parents[1] / "src")
    wheel, = directory.glob("*.whl")
    sdist, = directory.glob("*.tar.gz")
    with ZipFile(wheel) as archive:
        names = [n for n in archive.namelist() if not n.endswith("/") and not n.split("/")[0].endswith(".dist-info")]
        compare(expected, names, archive.read)
    prefix = sdist.name.removesuffix(".tar.gz") + "/src/amazonia/"
    with tarfile.open(sdist) as archive:
        members = [m for m in archive if m.name.startswith(prefix) and not m.isdir()]
        if any(not m.isfile() for m in members):
            raise ValueError("Non-file runtime entry")
        names = ["amazonia/" + m.name[len(prefix):] for m in members]
        compare(expected, names, lambda n: archive.extractfile(prefix + n[len("amazonia/"):]).read())
    print(f"Verified {len(expected)} runtime files in both archives")
    for path in (wheel, sdist):
        print(path.name, sha256(path.read_bytes()).hexdigest())


if __name__ == "__main__":
    main(Path(sys.argv[1]))
