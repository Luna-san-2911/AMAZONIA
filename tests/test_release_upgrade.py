"""Release gate. Run only with a native test state and full git history."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

import pytest

PREVIOUS = "544c8f5d3c4285573dc27b3e3ac2f05a34c311ef"


def test_release_upgrade(tmp_path, mock_provider):
    if not os.environ.get("AMAZONIA_R24_GATE"):
        pytest.skip("Explicit release gate requires git history, build and installed Egin")
    repo = Path(__file__).resolve().parents[1]
    archive = tmp_path / "previous.zip"
    subprocess.run(["git", "archive", "--format=zip", "-o", archive, PREVIOUS], cwd=repo, check=True)
    with zipfile.ZipFile(archive) as source:
        source.extractall(tmp_path / "old")
    old, new = tmp_path / "a", tmp_path / "b"
    for source, target in [(tmp_path / "old", old), (repo, new)]:
        subprocess.run([sys.executable, "-m", "build", "--wheel", "--outdir", target, source],
                       check=True, stdout=subprocess.DEVNULL)
        wheel, = target.glob("*.whl")
        subprocess.run([sys.executable, "-m", "pip", "install", "--no-deps", "--target",
                        target / "pkg", wheel], check=True)
    live = os.environ["AMAZONIA_R24_GATE"] == "nemotron"
    endpoint = "nemotron" if live else mock_provider.url

    def run(version, phase):
        subprocess.run([sys.executable, "-I", Path(__file__).with_name("release_worker.py"),
                        version / "pkg", phase, endpoint], cwd=tmp_path, check=True, timeout=140)

    run(old, "seed")
    metadata = json.loads((tmp_path / "fixture.json").read_text())
    if not live:
        mock_provider.replies.extend([("amazonia__action_history", metadata["query"]), "rejected"])
    run(old, "pause")
    shutil.copytree(tmp_path / "home", tmp_path / "backup")
    run(new, "resume")
    (tmp_path / "home").rename(tmp_path / "upgraded")
    (tmp_path / "backup").rename(tmp_path / "home")
    run(old, "rollback")
    assert len(mock_provider.requests) == (0 if live else 2)
