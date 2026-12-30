"""Offline inputs shared by the signed proposal replay and its reference capture."""

from types import SimpleNamespace

from amazonia.models import Resources
from amazonia.scientific_qc import Criterion, QCPlan
from r38.test_r38_preflight_readonly import PARAMETERS, World


def proposal_cases(home, tmp_path, monkeypatch):
    monkeypatch.setattr("amazonia.learning.time", SimpleNamespace(time=lambda: 1_700_000_000.0))
    world = World(home, tmp_path, monkeypatch, None)
    (tmp_path / ".git").mkdir()
    world.store.put("hosts", "host-1", {"host": world.register_host(True)["host"]})
    monkeypatch.setattr("amazonia.investigations.git", lambda *args: "a" * 40)
    monkeypatch.setattr("amazonia.egin_runtime.LOCAL_URL", "http://127.0.0.1:11434")
    world.store.put("research_dossiers", "sample", {
        "request": {"project": "repo-1", "question": "Compare fixture results"},
        "records": [{"title": "Synthetic source", "abstract": "Synthetic excerpt"}],
    })
    for name in ("fixture.png", "fixture.pdf"):
        (tmp_path / name).write_bytes(b"fixture artifact")
    task = {"id": "read", "objective": "Read the README"}
    investigation = {"project": "repo-1", "batch_id": "read", "tasks": [task]}
    dossier = {**investigation, "dossier_id": "sample"}
    visual = {"project": "repo-1", "path": "fixture.png", "question": "What is shown?"}
    entire = {"project": "repo-1", "enabled": False}
    campaign = world.submit_campaign(True)
    qc = QCPlan(campaign="c-1", fingerprint=campaign["fingerprint"], validator="/srv/validate.py",
                validator_sha256="b" * 64, resources=Resources("cpu", 1, 100, 5),
                criteria=[Criterion("support", "min", 3)]).record()
    browser = world.browser_check(True)
    del browser["hashes"]
    code = {"project": "repo-1", "task_id": "read", "objective": "Read the README"}
    monkeypatch.setattr("amazonia.method_memory.reusable_method",
                        lambda *args: {"scope": "Synthetic scope", "revision": "b" * 64})
    monkeypatch.setattr("amazonia.managed_code.test_runtime_available", lambda store: True)
    from amazonia.project_tests import COLLECTION
    world.store.put(COLLECTION, "repo-1", {"preflight_tests": [["pytest"]]})
    cases = {
        "authorize_entire_capture": entire,
        "authorize_entire_review": entire,
        "authorize_project": {"grant": world.authorize_project(True)["grant"]},
        "browser_check": browser,
        "code_task": code,
        "inspect_local": {"project": "repo-1", "path": "fixture.png"},
        "investigate_code": investigation,
        "investigate_dossier": dossier,
        "learn_instinct": world.instinct_request("read-first"),
        "prepare_learning_update": world.learning()[0],
        "remember": {"project": "repo-1", "text": "Remember the established inputs."},
        "submit_campaign": {"contract": campaign["contract"]},
        "submit_scientific_qc": {"host": "host-1", "id": "c-1", "plan": qc},
        "visual_review": visual,
    }
    evaluation = world.evaluate_learning_update(True)
    cases["evaluate_learning_update"] = {
        key: evaluation[key] for key in ("update", "cases", "model", "timeout")
    }
    for name, factory in PARAMETERS.items():
        if name not in cases:
            cases[name] = factory(world, True)
    for name in ("start_evolution", "schedule_evolution"):
        cases[name]["model"] = "ollama-local:fixture"

    variants = [
        ("code_task", "method-and-default-tests", {**code, "write": True, "method": "review",
                                                   "method_scope": "Synthetic scope"}),
        ("code_task", "legacy-capture-false", {**code, "capture_entire": False}),
        ("code_task", "write-and-test", {**code, "write": True, "timeout": 300,
                                        "preflight_tests": [["pytest"]], "model": "ollama-local:other"}),
        ("investigate_code", "decomposed", {"project": "repo-1", "batch_id": "read",
                                          "objective": "Read", "components": ["src", "tests"]}),
        ("investigate_dossier", "abstracts", {**dossier, "include_abstracts": True, "parallel": 1}),
        ("visual_review", "pdf-page", {**visual, "path": "fixture.pdf", "page": 2}),
        ("inspect_local", "offset", {"project": "repo-1", "path": "fixture.png", "offset": 1}),
        ("start_evolution", "default-model", {k: v for k, v in cases["start_evolution"].items() if k != "model"}),
        ("schedule_evolution", "default-model", {k: v for k, v in cases["schedule_evolution"].items() if k != "model"}),
        ("submit_campaign", "with-qc", {**cases["submit_campaign"], "qc_plan": qc}),
        ("test_worktree", "default-timeout", {"key": "w-known", "argv": ["pytest"]}),
        ("search_literature", "default-limit", {"query": "variant calling"}),
        ("search_repositories", "default-limit", {"query": "variant calling"}),
    ]
    return [(name, "standard", request) for name, request in sorted(cases.items())] + variants
