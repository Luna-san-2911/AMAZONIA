"""Check release archives against the complete agent definition in the checkout."""
from pathlib import Path
import sys
import tarfile
from zipfile import ZipFile


def main(directory):
    source = Path(__file__).resolve().parents[1] / "src"
    expected = {p.relative_to(source).as_posix(): p.read_bytes()
                for p in (source / "amazonia/agent").rglob("*") if p.is_file()}
    expected.update({p.relative_to(source).as_posix(): p.read_bytes()
                     for p in (source / "amazonia").glob("*.py")})
    patch = "amazonia/patches/egin-no-runtime-download.patch"
    wheel, = directory.glob("*.whl")
    sdist, = directory.glob("*.tar.gz")
    with ZipFile(wheel) as archive:
        names = set(archive.namelist())
        assert archive.read(patch) == (source / patch).read_bytes()
        assert {n for n in names if n.startswith("amazonia/agent/")} == {
            n for n in expected if n.startswith("amazonia/agent/")}
        for name, data in expected.items():
            assert archive.read(name) == data, name
        assert not any(n.startswith(("amazonia/skills/", "amazonia/roles/")) for n in names)
        for module in ("egin_runtime", "egin_install", "egin_bridge", "core_tools", "project_worker"):
            assert "amazonia/" + module + ".py" in names, module
        assert "amazonia/pi_managed.mjs" not in names
    with tarfile.open(sdist) as archive:
        for name, data in {**expected, patch: (source / patch).read_bytes()}.items():
            path = sdist.name.removesuffix(".tar.gz") + "/src/" + name
            assert archive.extractfile(path).read() == data, path
    print(f"Verified {len(expected)} agent and runtime files in {wheel.name} and {sdist.name}")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
