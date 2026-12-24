"""Exercise each distribution in its own disposable environment."""
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import venv


def main(directory):
    wheel, = directory.glob("*.whl")
    source, = directory.glob("*.tar.gz")
    for package in (wheel, source):
        with TemporaryDirectory(prefix="amazonia-release-") as tmp:
            root = Path(tmp)
            venv.EnvBuilder(with_pip=True).create(root)
            scripts = root / ("Scripts" if os.name == "nt" else "bin")
            python = scripts / ("python.exe" if os.name == "nt" else "python")
            cli = scripts / ("amazonia.exe" if os.name == "nt" else "amazonia")
            for command in ([python, "-Im", "pip", "install", str(package.resolve())],
                            [python, "-Im", "pip", "check"], [cli, "--help"],
                            [python, "-I", Path(__file__).resolve().with_name("check_installed.py")]):
                subprocess.run(command, cwd=root, check=True, timeout=300)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
