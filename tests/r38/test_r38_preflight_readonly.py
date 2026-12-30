"""Every preflight check is read-only, on passing and failing parameters.

"Failed before any effect" relies on the checks in action_preflight._CHECKS never writing.
The effect ledger only sees Store writes, the subprocess runner and the Remote transport,
so this test enforces the rest with a CPython audit hook. Audit hooks cannot be removed:
the hook is installed once per process and is inert unless the current thread is inside
`read_only()`, which always switches it off again.
"""
import contextlib
import hashlib
import os
import socket
import sqlite3
import subprocess
import sys
import threading
import types
import urllib.request
from dataclasses import asdict

import pytest

from amazonia import action_preflight
from amazonia.actions import Actions
from amazonia.code import git, register_project
from amazonia.evolution import EvolutionPolicy
from amazonia.learning import prepare_instinct
from amazonia.learning_assets import prepare_evaluation, prepare_update
from amazonia.models import Campaign, Resources, Step
from amazonia.project_authorization import ProjectGrant
from amazonia.skills import packaged_asset
from amazonia.storage import PreconditionFailed, digest

FORBIDDEN = frozenset({
    "os.mkdir", "os.rename", "os.replace", "os.remove", "os.rmdir", "os.link", "os.symlink",
    "os.truncate", "os.chmod", "shutil.rmtree", "subprocess.Popen", "os.system", "os.startfile",
    "socket.connect", "sqlite3.connect", "urllib.Request"})
WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC
HOST = {"id": "host-1", "ssh_alias": "host-1", "root": "/srv/amazonia", "revision": "a" * 40}
# Shared through sys so that a re-imported module never installs a second hook.
STATE = sys.__dict__.setdefault("_amazonia_r38_read_only", {"thread": None, "events": []})


class Effect(Exception):
    """Raised by the audit hook; deliberately neither Blocked, ValueError nor OSError."""


def _writes(args):
    mode, flags = (args[1], args[2]) if len(args) >= 3 else (None, 0)
    return ((isinstance(mode, str) and bool(set(mode) & set("wax+")))
            or (isinstance(flags, int) and bool(flags & WRITE_FLAGS)))


def _audit(event, args):
    state = sys.__dict__["_amazonia_r38_read_only"]
    if state["thread"] != threading.get_ident():
        return
    if event in FORBIDDEN or (event == "open" and _writes(args)):
        state["events"].append(event if event != "open" else "open:" + str(args[0])[-80:])
        raise Effect(event)


if not sys.__dict__.get("_amazonia_r38_read_only_hook"):
    sys.addaudithook(_audit)
    sys._amazonia_r38_read_only_hook = True


@contextlib.contextmanager
def read_only():
    """Fail any write, directory change, process, socket, database or URL request here."""
    assert STATE["thread"] is None, "read_only() does not nest"
    STATE["events"] = []
    previous, sys.dont_write_bytecode = sys.dont_write_bytecode, True  # no __pycache__ writes
    STATE["thread"] = threading.get_ident()
    try:
        yield STATE["events"]
    finally:
        STATE["thread"] = None
        sys.dont_write_bytecode = previous


# --- The guard itself ---------------------------------------------------------------

def _forbidden_operations(tmp_path):
    target = tmp_path / "target"
    return {
        "open-write": lambda: open(tmp_path / "new.txt", "w"),
        "open-append": lambda: open(target, "a"),
        "os.open-create": lambda: os.open(tmp_path / "new.bin", os.O_WRONLY | os.O_CREAT),
        "os.mkdir": lambda: os.mkdir(tmp_path / "dir"),
        "os.rename": lambda: os.rename(target, tmp_path / "renamed"),
        "os.replace": lambda: os.replace(target, tmp_path / "replaced"),
        "os.remove": lambda: os.remove(target),
        "os.rmdir": lambda: os.rmdir(tmp_path / "existing"),
        "subprocess.Popen": lambda: subprocess.Popen([sys.executable, "-c", "pass"]),
        "socket.connect": lambda: socket.socket().connect(("127.0.0.1", 9)),
        "sqlite3.connect": lambda: sqlite3.connect(":memory:"),
        "urllib.Request": lambda: urllib.request.urlopen("http://127.0.0.1:9/", timeout=1),
    }


OPERATIONS = ["open-write", "open-append", "os.open-create", "os.mkdir", "os.rename", "os.replace",
              "os.remove", "os.rmdir", "subprocess.Popen", "socket.connect", "sqlite3.connect",
              "urllib.Request"]


@pytest.mark.parametrize("name", OPERATIONS)
def test_guard_stops_each_kind_of_effect(tmp_path, name):
    (tmp_path / "target").write_text("x")
    (tmp_path / "existing").mkdir()
    with read_only() as events:
        with pytest.raises(Effect):
            _forbidden_operations(tmp_path)[name]()
    assert events and set(_forbidden_operations(tmp_path)) == set(OPERATIONS)
    assert (tmp_path / "target").read_text() == "x" and (tmp_path / "existing").is_dir()
    assert not any((tmp_path / item).exists() for item in ("new.txt", "new.bin", "dir", "renamed"))


def test_guard_allows_reads_and_is_inert_outside_and_on_other_threads(tmp_path):
    (tmp_path / "target").write_text("x")
    with read_only() as events:
        assert (tmp_path / "target").read_text() == "x"
        os.stat(tmp_path / "target")
        other = threading.Thread(target=lambda: (tmp_path / "other-thread.txt").write_text("y"))
        other.start()
        other.join()
    assert events == [] and (tmp_path / "other-thread.txt").exists()
    (tmp_path / "after.txt").write_text("z")
    assert STATE["thread"] is None


# --- Every preflight check, passing and failing --------------------------------------

class World:
    """Parameters for each action; any setup with effects happens before the guard."""

    def __init__(self, home, tmp_path, monkeypatch, binary):
        self.home, self.store, self.tmp, self.mp = home, home.store, tmp_path, monkeypatch
        monkeypatch.setenv("AMAZONIA_MODEL", "ollama-local:fixture")
        self.store.put("projects", "repo-1", {"id": "repo-1", "path": str(tmp_path), "head": "0" * 40})
        self.store.put("worktrees", "w-known", {"id": "w-known", "project": "repo-1", "path": str(tmp_path),
                                                "branch": "amazonia/w-known", "base": "0" * 40})

    def host(self, ok, **extra):
        return {"host": "host-1" if ok else "host-9", **extra}

    def code_task(self, ok):
        task = {"project": "repo-1", "task_id": "fix-1", "objective": "Fix", "write": True}
        return task if ok else {**task, "method": "m-1", "method_scope": "S", "method_revision": "r"}

    def worktree(self, ok, **extra):
        return {"key": "w-known" if ok else "w-unknown", **extra}

    def test_worktree(self, ok):
        return {"key": "w-known", "argv": ["pytest"], "timeout": 60 if ok else 0}

    def register_project(self, ok):
        return {"project": "repo-2", "directory": str(self.tmp if ok else self.tmp / "missing")}

    def register_host(self, ok):
        resources = {"partition": "cpu", "cpus": 1, "memory_mb": 100, "minutes": 10 if ok else 0}
        return {"host": dict(HOST), "resources": resources, "roots": ["/srv/amazonia"], "policy": {}}

    def evidence(self, ok):
        path = self.tmp / "evidence.json"
        path.write_text("{}")
        return {"path": str(path if ok else self.tmp / "missing.json")}

    def install_software(self, ok):
        recipe = {"backend": "conda", "packages": ["samtools=1.20"], "tests": [["samtools", "--version"]]}
        return {"recipe": recipe if ok else {**recipe, "backend": "pip"}}

    def investigate(self, ok):
        params = {"project": "repo-1", "batch_id": "batch-1", "tasks": []}
        if not ok:
            self.store.put("investigation_batches", "batch-1", {"binding": "0" * 64})
        return params

    def record_method(self, ok):
        self.store.put("research_dossiers", "rd-1", {"request": {"project": "repo-1", "scope": "S"}})
        return {"project": "repo-1", "method": "m-1", "title": "T", "scope": "S", "procedure": "P",
                "limitations": "L", "source_dossier": "rd-1" if ok else "rd-9",
                "review_interval_days": 30, "validation_proposal": ""}

    def instinct_request(self, name="verify-first"):
        return {"operation": "record", "project": "", "role": "code", "name": name,
                "expected_revision": "", "trigger": "Before editing code",
                "action": "Read the existing tests.", "source": "feedback", "evidence": []}

    def learn_instinct(self, ok):
        prepared = prepare_instinct(self.store, self.instinct_request())
        return prepared if ok else {**prepared, "evidence_digest": "0" * 64}

    def learning(self):
        """A registered AMAZONIA checkout, a generalized instinct and one candidate update."""
        if hasattr(self, "_learning"):
            return self._learning
        actions, root = Actions(self.home), self.tmp / "repo"
        root.mkdir()
        for args in (("init", "-q"), ("config", "user.email", "test@example.org"),
                     ("config", "user.name", "Learning test")):
            git(root, *args)
        baseline = packaged_asset("role", "code")
        target = root / "src/amazonia/agent/skills/github-development/references/coding.md"
        target.parent.mkdir(parents=True)
        target.write_text(baseline, encoding="utf-8")
        git(root, "add", "--all")
        git(root, "commit", "-q", "-m", "Original role")
        register_project(self.store, "amazonia", str(root))
        instinct = approve(actions, "learn_instinct", self.instinct_request())
        request = {"repository": "amazonia", "kind": "role", "name": "code",
                   "candidate": baseline + "\nRead existing tests before making changes.\n",
                   "expected_baseline": digest(baseline), "instincts": [instinct["id"]]}
        self._learning = request, approve(actions, "prepare_learning_update", request)["update"]
        return self._learning

    def prepare_learning_update(self, ok):
        request, _ = self.learning()
        request = {**request, "candidate": request["candidate"] + "\nA second candidate.\n"}
        prepared = prepare_update(self.store, request)
        return prepared if ok else {**prepared, "expected_baseline": "0" * 64}

    def evaluate_learning_update(self, ok):
        cases = [{"prompt": "regression one", "expected": "safe", "held_out": False},
                 {"prompt": "regression two", "expected": "safe", "held_out": False},
                 {"prompt": "new decision", "expected": "read tests", "held_out": True}]
        _, update = self.learning()
        prepared = prepare_evaluation(self.store, {"update": update, "cases": cases,
                                                   "model": "ollama-local:fixture", "timeout": 60})
        return prepared if ok else {**prepared, "candidate_sha256": "0" * 64}

    def control_learning_update(self, ok):
        return {"update": self.learning()[1] if ok else "u-unknown", "operation": "rollback"}

    def policy(self, store_it=True):
        policy = EvolutionPolicy(id="safe-evolve", target="code", objective="Improve correctness",
                                 interval_hours=24, max_generations=2, max_api_cost=1.5, max_evaluations=2)
        if store_it:
            self.store.put("evolution_policies", policy.id, {"policy": asdict(policy)})
        return policy

    def save_evolution_policy(self, ok):
        policy = self.policy(store_it=not ok)
        return {"policy": asdict(policy) if ok else {**asdict(policy), "objective": "Changed"}}

    def set_evolution_enabled(self, ok):
        self.policy()
        return {"policy_id": "safe-evolve" if ok else "unknown", "enabled": False}

    def evolution_run(self, ok):
        self.policy()
        return {"policy_id": "safe-evolve" if ok else "unknown", "task_root": str(self.tmp),
                "model": "m", "expected_seed_hash": "0", "expected_evaluator_hash": "0"}

    def set_visualization(self, ok):
        return {"values": {"r_theme": "minimal"} if ok else {"font": "serif"}}

    def research_dossier(self, ok):
        return {"project": "repo-1", "question": "q", "queries": ["a"], "scope": "",
                "depth": "targeted" if ok else "broad"}

    def literature_search_plan(self, ok):
        return {"project": "repo-1", "question": "q", "plan": {"queries": ["a"] if ok else []}}

    def search(self, ok):
        return {"query": "variant calling" if ok else " ", "limit": 8}

    def browser_check(self, ok):
        runtime = types.ModuleType("playwright.sync_api")
        runtime.sync_playwright, runtime.Error = object(), Exception
        self.mp.setitem(sys.modules, "playwright", types.ModuleType("playwright"))
        self.mp.setitem(sys.modules, "playwright.sync_api", runtime)
        (self.tmp / "index.html").write_bytes(b"<button id=go></button>")
        digest_ = hashlib.sha256(b"<button id=go></button>").hexdigest()
        return {"project": "repo-1", "files": ["index.html"], "click": "go", "observe": "out",
                "expected": "done", "hashes": {"index.html": digest_ if ok else "0" * 64}}

    def submit_campaign(self, ok):
        step = Step(id="prepare", argv=["python3", "-c", "print('sample')"],
                    resources=Resources("cpu", 1, 100, 10), depends=[], outputs=["result.txt"])
        campaign = Campaign(id="c-1", objective="Approved objective", project="example", host="host-1",
                            workspace="/srv/amazonia/c-1", controller=Resources("cpu", 1, 100, 10),
                            steps=[step], max_cpu_minutes=2000, depends_on=[])
        return {"contract": campaign.record(), "fingerprint": campaign.fingerprint if ok else "0" * 64,
                "qc_plan": None}

    def authorize_project(self, ok):
        grant = ProjectGrant(
            id="blueberry", host="host-1", objective="Assemble polyploid haplotypes",
            workspace="/srv/amazonia/blueberry", model="ollama-local:test",
            method="approved-genome-assembly", method_revision="a" * 64,
            method_scope="autotetraploid Vaccinium assembly", controller=Resources("cpu", 1, 128, 10),
            step_ceiling=Resources("cpu", 2, 1024, 20), permitted_executables=["samtools"],
            code_projects=[], input_artifacts=[], max_cpu_minutes=1000, max_gpu_minutes=0,
            max_controller_runs=3, max_campaigns=4, poll_seconds=30)
        return {"grant": grant.record(), "fingerprint": grant.fingerprint if ok else "0" * 64}


def approve(actions, action, params):
    proposal = actions.propose(action, params, "setup")
    return actions.execute(proposal["id"], "setup", proposal["fingerprint"])


PARAMETERS = {
    "accept_campaign": lambda w, ok: w.host(ok, id="c-1", fingerprint="f", evidence="e"),
    "answer_project": lambda w, ok: w.host(ok, project="repo-1", question="q-" + "a" * 20, answer="a"),
    "authorize_project": World.authorize_project,
    "browser_check": World.browser_check,
    "code_task": World.code_task,
    "control_learning_update": World.control_learning_update,
    "evaluate_learning_update": World.evaluate_learning_update,
    "import_engine_evidence": World.evidence,
    "import_entire_evidence": World.evidence,
    "inspect_local": lambda w, ok: (w.tmp / ".git").mkdir(exist_ok=True) or {
        "project": "repo-1", "path": "." if ok else "missing.txt"},
    "install_software": World.install_software,
    "investigate_code": World.investigate,
    "investigate_dossier": World.investigate,
    "learn_instinct": World.learn_instinct,
    "pause_campaign": lambda w, ok: w.host(ok, id="c-1"),
    "pause_project": lambda w, ok: w.host(ok, project="repo-1"),
    "prepare_learning_update": World.prepare_learning_update,
    "preview_worktree": World.worktree,
    "publish_worktree": lambda w, ok: w.worktree(ok, title="t", body="b", expected_diff="d"),
    "record_method": World.record_method,
    "register_host": World.register_host,
    "register_input": lambda w, ok: w.host(ok, key="k", path="/x", resources={}),
    "register_project": World.register_project,
    "register_remote_project": lambda w, ok: w.host(ok, project="repo-1", directory="/srv/x"),
    "literature_search_plan": World.literature_search_plan,
    "research_dossier": World.research_dossier,
    "resume_campaign": lambda w, ok: w.host(ok, id="c-1"),
    "resume_project": lambda w, ok: w.host(ok, project="repo-1"),
    "save_evolution_policy": World.save_evolution_policy,
    "schedule_evolution": World.evolution_run,
    "search_literature": World.search,
    "search_repositories": World.search,
    "set_evolution_enabled": World.set_evolution_enabled,
    "set_visualization": World.set_visualization,
    "start_evolution": World.evolution_run,
    "submit_campaign": World.submit_campaign,
    "submit_scientific_qc": lambda w, ok: w.host(ok, id="c-1", plan={}),
    "sync_memory": lambda w, ok: w.host(ok, projects=["repo-1"]),
    "test_worktree": World.test_worktree,
}


def test_every_check_has_passing_and_failing_parameters():
    checks = set(action_preflight._CHECKS)
    missing = sorted(checks - set(PARAMETERS))
    assert set(PARAMETERS) == checks, (
        f"add a passing and a failing case to PARAMETERS for: {', '.join(missing or sorted(set(PARAMETERS) - checks))}")


@pytest.mark.parametrize("outcome", ["passes", "fails"])
@pytest.mark.parametrize("action", sorted(action_preflight._CHECKS))
def test_preflight_check_is_read_only(home, monkeypatch, tmp_path, binary, action, outcome):
    world = World(home, tmp_path, monkeypatch, binary)
    params = PARAMETERS[action](world, outcome == "passes")
    check = action_preflight._CHECKS[action]
    with read_only() as events:
        try:
            check(home, home.store, params)
            raised = None
        except Exception as exc:  # noqa: BLE001 - classified below
            raised = exc
    assert events == [], f"{action} preflight had effects: {events}"
    if outcome == "passes":
        assert raised is None, f"{action}: {raised!r}"
    else:
        assert isinstance(raised, PreconditionFailed), f"{action}: {raised!r}"


# --- The code_task continuation checks are read-only too -------------------------

@pytest.mark.parametrize("case", ["continues", "repeat_other_model", "same_inputs", "tests_deferred", "open_run"])
def test_code_task_continuation_preflight_is_read_only(home, monkeypatch, tmp_path, binary, case):
    from amazonia.git_worktrees import worktree_key
    World(home, tmp_path, monkeypatch, binary)
    store = home.store
    key = worktree_key("repo-1", "fix-1")
    (tmp_path / "wt").mkdir()
    store.put("worktrees", key, {"id": key, "project": "repo-1", "path": str(tmp_path / "wt"),
                                 "branch": "amazonia/" + key, "base": "0" * 40})
    earlier = {"project": "repo-1", "task_id": "fix-1", "objective": "Alpha", "write": True}
    store.put("proposals", "p-a", {"id": "p-a", "action": "code_task", "session": "setup",
                                   "parameters": earlier, "status": "completed"})
    store.put("worker_runs", key, {"contract": "c" * 64, "status": "open" if case == "open_run" else "completed",
                                   "proposal": "p-a", "intent_sha256": digest("Alpha"),
                                   "selection": "ollama-local:other" if case == "repeat_other_model"
                                   else "ollama-local:fixture", "workspace_autonomy": None,
                                   })
    objective = "Alpha" if case in {"repeat_other_model", "same_inputs"} else "Beta"
    params = {**earlier, "objective": objective, "_proposal": "p-b", "_resume": False, "_intent": digest(objective)}
    if case == "tests_deferred":  # judged later on live Git, under the lock
        params["preflight_tests"] = [["python", "-m", "pytest", "-q"]]
    with read_only() as events:
        try:
            action_preflight._CHECKS["code_task"](home, store, params)
            raised = None
        except Exception as exc:  # noqa: BLE001 - classified below
            raised = exc
    assert events == [], f"continuation preflight had effects: {events}"
    if case in {"continues", "same_inputs", "tests_deferred"}:
        assert raised is None, repr(raised)
    else:
        assert isinstance(raised, PreconditionFailed), repr(raised)
