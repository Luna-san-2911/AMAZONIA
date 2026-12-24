"""Prepare one official MLE-bench competition with a vault-held Kaggle credential."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

import keyring
import yaml


def outside(path):
    root = path.expanduser().resolve()
    if root.is_relative_to(Path(__file__).resolve().parents[1]):
        raise ValueError("Benchmark storage must be outside the checkout")
    return root


COMPETITIONS = ("spaceship-titanic", "spooky-author-identification",
                "leaf-classification", "detecting-insults-in-social-commentary",
                "random-acts-of-pizza", "nomad2018-predict-transparent-conductors")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("competition", choices=COMPETITIONS)
    parser.add_argument("--root", type=Path, default=Path.home() / "AMAZONIA-bench")
    args = parser.parse_args()
    root = outside(args.root)
    credentials = json.loads(keyring.get_password("AMAZONIA-bench", "kaggle") or "{}")
    if not credentials.get("username") or not credentials.get("key"):
        raise RuntimeError("Kaggle credential is unavailable in the Windows vault")
    python = root / "venv/Scripts/python.exe"
    if not python.is_file():
        raise RuntimeError("B1 MLE-bench environment is missing")
    data = root / "data"
    data.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="b2-kaggle-") as config:
        env = dict(os.environ, KAGGLE_CONFIG_DIR=config, PYTHONUTF8="1",
                   KAGGLE_USERNAME=credentials["username"], KAGGLE_KEY=credentials["key"])
        command = [str(python), "-X", "utf8", "-I", "-m", "mlebench.cli", "prepare", "-c",
                   args.competition, "--data-dir", str(data), "--skip-verification"]
        result = subprocess.run(command, cwd=root, env=env, stdin=subprocess.DEVNULL,
                                timeout=300, check=False)
    if result.returncode:
        raise RuntimeError("MLE-bench preparation failed. If competition rules require acceptance, review them in Kaggle first")
    source = data / args.competition
    verified = {}
    checkout = root / "mle-bench"
    expected_yaml = yaml.safe_load((checkout / "mlebench/competitions" / args.competition /
                                    "checksums.yaml").read_text(encoding="utf-8"))
    expected_files = {args.competition + ".zip": expected_yaml["zip"]}
    for section in ("public", "private"):
        expected_files.update({"prepared/" + section + "/" + name: value
                               for name, value in expected_yaml[section].items()})
    for name, expected in expected_files.items():
        path = source / name
        content = path.read_bytes()
        if path.suffix in {".csv", ".json", ".jsonl"}:
            # pandas writes CRLF on Windows. Official checksums cover LF files.
            content = content.replace(b"\r\n", b"\n")
            path.write_bytes(content)
        actual = hashlib.md5(content).hexdigest()
        if actual != expected:
            raise RuntimeError("Official MLE-bench checksum mismatch for " + name)
        verified[name] = actual
    print(json.dumps({"competition": args.competition, "data_dir": str(data),
                      "official_checksums_verified": verified}))


if __name__ == "__main__":
    main()
