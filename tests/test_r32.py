"""R32 independent transport and a paired offline replay with real scoring."""
import os
from pathlib import Path
import shutil

import pytest


@pytest.fixture
def runner(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import benchmark_r32
    return benchmark_r32


def test_minimal_loopback_tool_roundtrip(runner, mock_provider):
    from functools import partial

    def lookup(value: str) -> str:
        """Read a synthetic value."""
        return value

    mock_provider.replies.extend([("lookup", {"value": "fixture result"}), "done"])
    request = partial(runner.complete, mock_provider.url + "/v1", "nemotron-fixture")
    client = runner.MinimalSession(request, "Read the fixture.", [lookup])
    assert client.turn("Read it", timeout=5, max_steps=2) == {"text": "done", "completed": True}
    assert client.stats["model_calls"] == 2 and client.stats["prompt_tokens"] == 20
    assert "fixture result" in mock_provider.requests[-1]["messages"][-1]["content"]


def test_paid_endpoint_fails_closed(runner, tmp_path):
    with pytest.raises(ValueError, match="local mock"):
        runner.run_arm(tmp_path, "spaceship-titanic", "minimal", 1,
                       "https://api.navigator.ai.ufl.edu/v1", Path("docker"))


def test_offline_paired_pilot(runner, tmp_path, mock_provider):
    benchmark = os.environ.get("AMAZONIA_R32_BENCH")
    if not benchmark:
        pytest.skip("Set AMAZONIA_R32_BENCH to the prepared B4 benchmark root")
    source = Path(benchmark)
    shutil.copytree(source / "data", tmp_path / "data")
    # The runner uses only the pinned grader revision and prepared tables.
    shutil.copytree(source / "mle-bench" / ".git", tmp_path / "mle-bench" / ".git")
    task = "spaceship-titanic"
    plan = runner.frozen(tmp_path)
    body = ("from pathlib import Path\n"
            "Path('/output/submission.csv').write_bytes("
            "Path('/public/sample_submission.csv').read_bytes())\n")
    for arm in runner.ARMS:
        prefix = "amazonia__" if arm == "egin" else ""
        mock_provider.replies.extend([(prefix + "write_solution", {"content": body}),
                                      (prefix + "run_solution", {}), "Done"])
        receipt = runner.run_arm(tmp_path, task, arm, 1, mock_provider.url + "/v1", Path("docker"))
        assert receipt["report"]["valid_submission"]
    row, *unrun = runner.regrade(tmp_path, plan)
    assert row["egin_minus_minimal"] == 0
    for arm in runner.ARMS:
        assert row["arms"][arm]["first"] == row["arms"][arm]["final"]
        assert unrun[0]["arms"][arm]["status"] == "not_run"

    mock_provider.replies.append("No submission.")
    runner.run_arm(tmp_path, task, "minimal", 2, mock_provider.url + "/v1", Path("docker"))
    missing = runner.regrade(tmp_path, plan)[1]
    assert missing["arms"]["minimal"]["first"] == {"status": "missing"}
    assert missing["arms"]["minimal"]["final"] == {"status": "missing"}
    assert missing["egin_minus_minimal"] is None
