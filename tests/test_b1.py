import csv
from pathlib import Path
import runpy

import pytest

b1 = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/benchmark_b1.py"))


def test_scoring_inputs_separate_and_repeatable(tmp_path):
    for name in ("one", "two"):
        root = tmp_path / name
        root.mkdir()
        b1["fixture"](root)
        with (root / "public/test.csv").open() as stream:
            assert next(csv.reader(stream)) == ["PassengerId", "signal"]
        assert {p.name for p in (root / "public").iterdir()} == {"test.csv", "train.csv"}
    for path in ("public/train.csv", "public/test.csv", "private/answers.csv"):
        assert (tmp_path / "one" / path).read_bytes() == (tmp_path / "two" / path).read_bytes()


def test_checkout_excluded():
    with pytest.raises(ValueError):
        b1["outside"](Path(__file__).parent / "results")


def test_meter_counts_retries_and_blocks_other_routes():
    usage = b1["usage"]
    observations = [{"total_tokens": 12, "seconds": 1.5}] * 2
    limits = {"tokens": 24, "inference_calls": 2}
    assert usage(b1["ROUTE"], observations, limits) == {"calls": 2, "tokens": 24, "inference_seconds": 3}
    for invalid in (b1["LIMITS"], dict(limits, tokens=23), dict(limits, inference_calls=1)):
        with pytest.raises(ValueError):
            usage(b1["ROUTE"], observations, invalid)
    with pytest.raises(ValueError):
        usage("another", [], limits)


def test_recovery_and_label_integrity(tmp_path, monkeypatch):
    import json
    import subprocess
    import sys
    from types import SimpleNamespace

    run = b1["run_fixture"]
    monkeypatch.setitem(sys.modules, "mlebench", SimpleNamespace(__file__=str(tmp_path / "src/mlebench/__init__.py")))
    monkeypatch.setattr(subprocess, "check_output", lambda argv, **kw: b1["MLE"] if "rev-parse" in argv else "")
    prepared = run(tmp_path, "demo", True)
    assert prepared["status"] == "prepared"
    root = tmp_path / "runs/demo"
    count = []

    def interrupted(*args, **kwargs):
        count.append(1)
        raise subprocess.TimeoutExpired("fixture", 60)

    monkeypatch.setattr(subprocess, "run", interrupted)
    with pytest.raises(subprocess.TimeoutExpired):
        run(tmp_path, "demo")
    with pytest.raises(RuntimeError, match="Reconcile"):
        run(tmp_path, "demo")
    assert count == [1]
    assert json.loads((root / "checkpoint.json").read_text())["status"] == "running"
    (root / "private/answers.csv").write_text("changed")
    with pytest.raises(ValueError, match="Inputs"):
        run(tmp_path, "demo")
