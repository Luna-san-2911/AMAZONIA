"""B2 benchmark input, submission and replay boundaries."""
import csv
from pathlib import Path
import runpy

import pytest


b2 = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/benchmark_b2.py"))
pilot = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/benchmark_b2_pilot.py"))


def write_csv(path, headers, rows):
    with path.open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(headers)
        writer.writerows(rows)


def test_submission_requires_exact_test_ids_and_boolean_labels(tmp_path):
    pytest.importorskip("pandas")
    public = tmp_path / "public"
    public.mkdir()
    write_csv(public / "test.csv", ["PassengerId"], [["A"], ["B"]])
    submission = tmp_path / "submission.csv"
    write_csv(submission, ["PassengerId", "Transported"], [["A", "True"], ["B", "False"]])
    b2["validate_submission"](public, submission)
    write_csv(submission, ["PassengerId", "Transported"], [["B", "True"], ["A", "False"]])
    with pytest.raises(ValueError, match="invalid"):
        b2["validate_submission"](public, submission)
    write_csv(submission, ["PassengerId", "Transported"], [["A", "True"], ["B", "maybe"]])
    with pytest.raises(ValueError, match="invalid"):
        b2["validate_submission"](public, submission)


def test_public_manifest_rejects_extra_file(tmp_path):
    public = tmp_path / "public"
    public.mkdir()
    for name in b2["PUBLIC"]:
        (public / name).write_text("safe", encoding="utf-8")
    assert len(b2["public_manifest"](public)) == 4
    (public / "answers.csv").write_text("secret", encoding="utf-8")
    with pytest.raises(ValueError, match="four prepared public"):
        b2["public_manifest"](public)


def test_multiclass_submission_preserves_sample_ids(tmp_path):
    pytest.importorskip("pandas")
    public = tmp_path / "public"
    public.mkdir()
    write_csv(public / "sample_submission.csv", ["id", "A", "B"], [["x", 0.5, 0.5], ["y", 0.5, 0.5]])
    submission = tmp_path / "submission.csv"
    write_csv(submission, ["id", "A", "B"], [["x", 0.7, 0.3], ["y", 0.2, 0.8]])
    pilot["validate"](public, submission, "sample_submission.csv")
    write_csv(submission, ["id", "A", "B"], [["y", 0.7, 0.3], ["x", 0.2, 0.8]])
    with pytest.raises(ValueError, match="identifiers"):
        pilot["validate"](public, submission, "sample_submission.csv")
