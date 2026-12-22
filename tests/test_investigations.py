"""Human-approved temporary investigators, shared leases and durable receipts."""
from contextlib import ExitStack
import subprocess
from threading import Barrier

import pytest

from amazonia import investigations
from amazonia.actions import Actions
from amazonia.code import register_project
from amazonia.home import Home
from amazonia.storage import Blocked


def test_approved_investigators_resume_capacity_and_run_dependencies(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "analysis.py").write_text("cutoff = 8\n", encoding="utf-8")

    def git(*args):
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)

    git("init")
    git("add", "analysis.py")
    git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-m", "fixture")
    home = Home(tmp_path / "state", tmp_path / "vault")
    register_project(home.store, "code", str(repo))
    calls = []
    two_running = Barrier(2, timeout=4)

    class Session:
        def __init__(self, store, session, model, instructions, functions, **kwargs):
            self.tools = {fn.__name__: fn for fn in functions}
            assert kwargs["local_session"] and model == "ollama-local:fixture"
            assert {"read_code_range", "search_code", "prerequisite_findings"} <= self.tools.keys()
            assert {"edit_code", "write_code", "run_experiment", "propose"}.isdisjoint(self.tools)

        def turn(self, text, *, timeout, max_steps):
            if text.startswith("Synthesize"):
                assert '"a": "Find threshold"' in text and '"b": "Check cutoff"' in text
                text = text.splitlines()[0]
            calls.append(text)
            assert timeout <= 20 and max_steps == 12
            if text == "Synthesize":
                assert self.tools["prerequisite_findings"]() == {"a": "Find threshold", "b": "Check cutoff"}
            else:
                two_running.wait()
                assert self.tools["read_code_range"]("analysis.py")["text"].splitlines() == ["cutoff = 8"]
            return {"text": text}

    monkeypatch.setattr(investigations, "EginSession", Session)
    actions = Actions(home)
    params = {"project": "code", "batch_id": "analysis", "parallel": 2, "model": "ollama-local:fixture",
              "tasks": [{"id": "a", "objective": "Find threshold", "seconds": 20},
                        {"id": "b", "objective": "Check cutoff", "seconds": 20},
                        {"id": "review", "objective": "Synthesize", "seconds": 20,
                         "depends_on": ["a", "b"]}]}
    proposal = actions.propose("investigate_code", params, "fixture")
    assert not calls
    with pytest.raises(Blocked, match="approved"):
        actions.resume_investigation(proposal["id"], "fixture")
    with ExitStack() as held:
        for _ in range(5):
            held.enter_context(investigations.reasoning_slot(home.store))
        paused = actions.execute(proposal["id"], "fixture", proposal["fingerprint"])
    assert paused["status"] == "paused" and not calls
    result = actions.resume_investigation(proposal["id"], "fixture")
    assert result["status"] == "completed" and result["independently_verified"] is False
    assert result["findings"]["review"]["findings"] == "Synthesize"
    assert set(calls[:2]) == {"Find threshold", "Check cutoff"} and calls[2:] == ["Synthesize"]
    assert actions.resume_investigation(proposal["id"], "fixture") == result
    assert len(calls) == 3 and (repo / "analysis.py").read_text() == "cutoff = 8\n"


def test_investigation_rejects_cycles_before_creating_a_worktree(tmp_path):
    home = Home(tmp_path / "state", tmp_path / "vault")
    with pytest.raises(ValueError, match="acyclic"):
        Actions(home).propose("investigate_code", {"project": "code", "batch_id": "bad",
            "model": "ollama-local:fixture", "tasks": [{"id": "self", "objective": "Inspect",
                                                       "depends_on": ["self"]}]}, "fixture")
    assert not home.store.items("worktrees")


def test_dossier_workers_use_only_the_approved_packet(tmp_path, monkeypatch):
    home = Home(tmp_path / "state", tmp_path / "vault")
    dossier = {"request": {"project": "berry", "question": "Compare fixture results"},
               "records": [{"title": "Synthetic source", "abstract": "private excerpt"}]}
    home.store.put("research_dossiers", "sample", dossier)
    actions = Actions(home)
    params = {"project": "berry", "dossier_id": "sample", "batch_id": "review",
              "model": "ollama-local:fixture", "tasks": [{"id": "qc", "objective": "Identify missing verification"}]}

    class Session:
        def __init__(self, store, session, model, instructions, functions, **kwargs):
            self.tools = {fn.__name__: fn for fn in functions}

        def turn(self, text, *, timeout, max_steps):
            assert set(self.tools) == {"read_dossier_evidence", "prerequisite_findings",
                                       "read_prerequisite_report"}
            source = self.tools["read_dossier_evidence"]()["sources"][0]
            assert source["title"] == "Synthetic source" and "abstract_excerpt" not in source
            return {"text": "Independent validation is still required."}

    monkeypatch.setattr(investigations, "EginSession", Session)
    proposal = actions.propose("investigate_dossier", params, "fixture")
    result = actions.execute(proposal["id"], "fixture", proposal["fingerprint"])
    assert result["dossier_id"] == "sample" and not result["independently_verified"]
    assert not home.store.items("worktrees")
    stale = actions.propose("investigate_dossier", {**params, "batch_id": "stale"}, "fixture")
    dossier["records"][0]["title"] = "Edited source"
    home.store.put("research_dossiers", "sample", dossier)
    with pytest.raises(Blocked, match="evidence changed"):
        actions.execute(stale["id"], "fixture", stale["fingerprint"])
