"""Check authorized visual routing with the verified native process and mock inference."""
import os
from pathlib import Path

import pytest

from amazonia.actions import Actions
from amazonia.home import Home
from amazonia.storage import Blocked


def test_native_visual_review_binds_artifact_and_sends_only_after_approval(tmp_path, mock_provider, monkeypatch):
    source = os.environ.get("AMAZONIA_EGIN_TEST_STATE")
    if not source:
        pytest.skip("Set AMAZONIA_EGIN_TEST_STATE to the installed Egin state directory")
    Image = pytest.importorskip("PIL.Image")
    home = Home(tmp_path / "state", tmp_path / "vault")
    from amazonia.storage import Store
    home.store.put("runtime", "egin", Store(Path(source)).get("runtime", "egin"))
    monkeypatch.setattr("amazonia.egin_runtime.LOCAL_URL", mock_provider.url)
    mock_provider.replies.append("The synthetic figure contains a rectangle.")
    repo = tmp_path / "workspace"
    repo.mkdir()
    image = Image.new("RGB", (80, 60), "white")
    image.paste("black", (10, 10, 60, 45))
    figure = repo / "fixture.png"
    image.save(figure)
    home.store.put("projects", "fixture", {"id": "fixture", "path": str(repo)})
    actions = Actions(home)
    request = {"project": "fixture", "path": "fixture.png", "question": "Describe the synthetic plot.",
               "model": "ollama-local:fixture"}
    proposal = actions.propose("visual_review", request, "fixture")
    assert not mock_provider.requests
    assert proposal["parameters"]["endpoint"] == mock_provider.url + "/v1"
    result = actions.execute(proposal["id"], "fixture", proposal["fingerprint"])
    assert "contains a rectangle" in result["review"] and not result["independently_verified"]
    assert result["artifact"]["sha256"] == proposal["parameters"]["sha256"]
    assert "vision_png" not in result["artifact"]
    assert "data:image/png;base64," in str(mock_provider.requests[0]["messages"])

    stale = actions.propose("visual_review", request, "fixture")
    image.paste("red", (0, 0, 10, 10))
    image.save(figure)
    with pytest.raises(Blocked, match="changed after"):
        actions.execute(stale["id"], "fixture", stale["fingerprint"])
    assert len(mock_provider.requests) == 1
