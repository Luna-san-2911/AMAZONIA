"""B5 long-run comparison: frozen commit source, plans, limits, identity guard and summaries."""
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import types

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
b3 = runpy.run_path(str(SCRIPTS / "benchmark_b3.py"))

B2_INSTRUCTIONS = ("You are AMAZONIA's Egin for one MLE-bench competition. "
                   "Use only the four public files through read_public. "
                   "Write a CPU Python solution with write_solution, then call run_solution. "
                   "The container has pandas and scikit-learn, reads /public and writes "
                   "/output/submission.csv. Use the exact sample submission schema and test ID order. "
                   "You have at most 3 executions. Hidden answers and the score are unavailable. "
                   "Do not install packages or use any network. Report what you did concisely.")
PILOT_INSTRUCTIONS = ("You are AMAZONIA's Egin. Solve this one MLE-bench competition "
                      "using only public inputs. Inspect the description, train and test files and sample "
                      "submission with read_public. Create a Python 3 solution using pandas, numpy and "
                      "scikit-learn with write_solution, then call run_solution with an empty object {}. "
                      "The container has no network, reads /public and writes /output/submission.csv. "
                      "Do not use hidden answers, external data or packages. At most three executions. "
                      "Report what you did concisely.")
FULL_IDENTITY = "Full identity\nSecond line\n"
RUNTIME = '''from pathlib import Path
from .storage import Store
AGENT = Path(__file__).parent / "agent"


def verified_binary(store):
    assert isinstance(store, Store)
    return Path("egin"), "e" * 64


class EginSession:
    def __init__(self, store, session, selection, instructions, functions):
        base = AGENT.joinpath("instructions.md").read_text(encoding="utf-8").strip()
        self.instructions = base + ("\\n\\n" + instructions.strip() if instructions.strip() else "")

    def _validate_turn(self, message, timeout, max_steps, steering_id, resume_slice):
        if not 1 <= max_steps <= 60 or not 1 <= timeout <= 3600:
            raise ValueError("Invalid Egin step budget")
'''
STUB_PILOT = '''import hashlib
import json
import os
from pathlib import Path
from amazonia.egin_runtime import EginSession

b2 = {"BASE": "unset"}
MAX_STEPS = 6
MAX_EXECUTIONS = 3
WALL_SECONDS = 900


def limits():
    return {"model_steps": MAX_STEPS, "worker_attempts": MAX_EXECUTIONS, "wall_seconds": WALL_SECONDS}


def task_instructions():
    return "Solve the task within %d executions." % MAX_EXECUTIONS


def pilot(root, competition, name, docker):
    run = Path(root) / "runs" / name
    run.mkdir(parents=True)
    if os.environ.get("STUB_CRASH"):
        raise RuntimeError("stub runner crashed")
    agent = EginSession(None, "pilot", "route", task_instructions(), [])
    state = run / "state/egin_sessions"
    state.mkdir(parents=True)
    first = {"role": "system", "content": agent.instructions.replace("\\n", "\\r\\n")}
    (state / "pilot.json").write_text(json.dumps({"messages": [first]}), encoding="utf-8")
    result = {"status": "model_stopped", "wall_seconds": 1.5, "model_status": "running",
              "config": {"competition": competition, "baseline": b2["BASE"], "binary_sha256": "e" * 64},
              "model_stats": {"model_calls": MAX_STEPS}, "attempts": [{}], "evaluator_execution": True,
              "report": {"score": 0.5, "valid_submission": True, "above_median": False}}
    (run / "result.json").write_text(json.dumps(result), encoding="utf-8")
    digest = hashlib.sha256((run / "result.json").read_bytes()).hexdigest()
    (run / "checkpoint.json").write_text(json.dumps({"result_sha256": digest}), encoding="utf-8")
    return result
'''
DRIVER = '''import json, runpy, sys
from pathlib import Path
b3 = runpy.run_path(sys.argv[1])
options = json.loads(sys.argv[4])
if options.get("r12"):
    b3["run_arm"].__globals__["R12"] = options["r12"]


def environment(live, runtime, docker):
    if options.get("environment") == "fail":
        raise RuntimeError("Environment preflight failed: Docker Desktop is not running")


args = b3["build_parser"]().parse_args(json.loads(sys.argv[3]))
try:
    if args.arm == "freeze":
        b3["freeze"](args, scripts=Path(sys.argv[2]))
    elif args.arm == "next":
        b3["next_run"](args)
    else:
        b3["run_arm"](args, scripts=Path(sys.argv[2]), environment=environment)
except Exception as exc:
    print("ERROR", type(exc).__name__, exc)
    sys.exit(3)
'''


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), "-c", "user.name=bench", "-c",
                           "user.email=bench@example.invalid", "-c", "commit.gpgsign=false", *args],
                          check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    repo = tmp_path / "repo"
    package = repo / "src/amazonia"
    (package / "agent/connections").mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "storage.py").write_text("class Store:\n    def __init__(self, root):\n        self.root = root\n",
                                        encoding="utf-8")
    (package / "egin_runtime.py").write_text(RUNTIME, encoding="utf-8")
    (package / "agent/instructions.md").write_text(FULL_IDENTITY, encoding="utf-8")
    (package / "agent/agent.toml").write_text('tool_style = "external"\n', encoding="utf-8")
    (package / "agent/connections/amazonia.toml").write_text("[amazonia]\n", encoding="utf-8")
    (repo / "README.md").write_text("not benchmarked\n", encoding="utf-8")
    git(tmp_path, "init", "-q", str(repo))
    git(repo, "config", "core.autocrlf", "true")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "fixture")
    return repo, git(repo, "rev-parse", "HEAD")


def tracked(repo, sha):
    return {"src/amazonia/__init__.py", "src/amazonia/storage.py", "src/amazonia/egin_runtime.py",
            "src/amazonia/agent/instructions.md", "src/amazonia/agent/agent.toml",
            "src/amazonia/agent/connections/amazonia.toml"}


def test_commit_source_is_extracted_once_and_verified_on_reuse(repo, tmp_path):
    repo, sha = repo
    root = tmp_path / "bench"
    root.mkdir()
    source = b3["extract_commit"](repo, sha, root)
    assert source == root / ("src-" + sha[:12]) / "src"
    assert (source / "amazonia/egin_runtime.py").is_file()
    assert not (source.parent / "README.md").exists()
    manifest = json.loads((source.parent / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["commit"] == sha and set(manifest["files"]) == tracked(repo, sha)
    digest = hashlib.sha256((source / "amazonia/agent/instructions.md").read_bytes()).hexdigest()
    assert manifest["files"]["src/amazonia/agent/instructions.md"]["sha256"] == digest
    assert b3["extract_commit"](repo, sha, root) == source
    target = source / "amazonia/agent/instructions.md"
    original = target.read_bytes()
    target.write_bytes(b"Edited identity\n")
    with pytest.raises(RuntimeError, match="changed"):
        b3["extract_commit"](repo, sha, root)
    target.write_bytes(original)
    (source / "amazonia/planted.py").write_text("x = 1\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="extra"):
        b3["extract_commit"](repo, sha, root)
    (source / "amazonia/planted.py").unlink()
    assert b3["extract_commit"](repo, sha, root) == source


def test_extraction_is_byte_identical_to_git_blobs(repo, tmp_path):
    repo, sha = repo
    root = tmp_path / "bench"
    root.mkdir()
    source = b3["extract_commit"](repo, sha, root)
    manifest = json.loads((source.parent / "manifest.json").read_text(encoding="utf-8"))
    for path in tracked(repo, sha):
        blob = git(repo, "rev-parse", f"{sha}:{path}")
        assert manifest["files"][path]["blob"] == blob
        raw = subprocess.run(["git", "-C", str(repo), "cat-file", "blob", blob], check=True,
                             capture_output=True).stdout
        assert (source.parent / path).read_bytes() == raw
    assert b"\r\n" not in (source / "amazonia/agent/instructions.md").read_bytes()


def test_commit_refuses_short_unknown_and_dirty_head(repo, tmp_path):
    repo, sha = repo
    root = tmp_path / "bench"
    root.mkdir()
    with pytest.raises(ValueError, match="40"):
        b3["extract_commit"](repo, sha[:12], root)
    with pytest.raises(ValueError, match="Unknown"):
        b3["extract_commit"](repo, "0" * 40, root)
    (repo / "src/amazonia/egin_runtime.py").write_text("AGENT = None\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Uncommitted"):
        b3["extract_commit"](repo, sha, root)
    assert not list(root.iterdir())
    git(repo, "commit", "-q", "-am", "second")
    (repo / "src/amazonia/__init__.py").write_text("# dirty\n", encoding="utf-8")
    source = b3["extract_commit"](repo, sha, root)
    assert (source / "amazonia/egin_runtime.py").read_text(encoding="utf-8").startswith("from pathlib")


def load_in_fresh_interpreter(source):
    code = ("import runpy, sys\nfrom pathlib import Path\n"
            "b3 = runpy.run_path(sys.argv[1])\n"
            "runtime = b3['load_runtime'](Path(sys.argv[2]))\n"
            "import amazonia.storage\n"
            "print(runtime.__file__)\nprint(amazonia.storage.__file__)\n")
    return subprocess.run([sys.executable, "-I", "-c", code, str(SCRIPTS / "benchmark_b3.py"), str(source)],
                          capture_output=True, text=True)


def test_frozen_runtime_and_its_imports_come_from_the_extracted_tree(repo, tmp_path):
    repo, sha = repo
    root = tmp_path / "bench"
    root.mkdir()
    source = b3["extract_commit"](repo, sha, root)
    loaded = load_in_fresh_interpreter(source)
    assert loaded.returncode == 0, loaded.stderr
    for line in loaded.stdout.split():
        assert Path(line).resolve().is_relative_to(source.resolve())
    assert b3["extract_commit"](repo, sha, root) == source  # no bytecode left behind
    (source / "amazonia/storage.py").unlink()
    with pytest.raises(RuntimeError, match="missing"):
        b3["extract_commit"](repo, sha, root)
    missing = load_in_fresh_interpreter(source)
    assert missing.returncode != 0 and "storage" in missing.stderr


def test_frozen_runtime_refuses_an_already_imported_package(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "amazonia", types.ModuleType("amazonia"))
    path = list(sys.path)
    with pytest.raises(RuntimeError, match="already imported"):
        b3["load_runtime"](tmp_path)
    assert sys.path == path


def test_minimal_agent_replaces_only_instructions(tmp_path):
    packaged = tmp_path / "packaged"
    (packaged / "connections").mkdir(parents=True)
    (packaged / "agent.toml").write_text("tool_style = \"external\"\n", encoding="utf-8")
    (packaged / "connections/amazonia.toml").write_text("[amazonia]\n", encoding="utf-8")
    (packaged / "instructions.md").write_text("Full identity\n", encoding="utf-8")
    agent = b3["minimal_agent"](tmp_path / "minimal-agent-abc", packaged)
    assert (agent / "agent.toml").read_bytes() == (packaged / "agent.toml").read_bytes()
    assert (agent / "instructions.md").read_bytes() == b3["MINIMAL_INSTRUCTIONS"]
    assert b3["minimal_agent"](agent, packaged) == agent
    assert not list((tmp_path / "locks").iterdir())
    (tmp_path / "locks/minimal-agent-abc.lock").write_text("", encoding="utf-8")
    with pytest.raises(RuntimeError, match="busy"):
        b3["minimal_agent"](agent, packaged, wait=0.2)
    (tmp_path / "locks/minimal-agent-abc.lock").unlink()
    (packaged / "agent.toml").write_text("tool_style = \"other\"\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="configuration changed"):
        b3["minimal_agent"](agent, packaged)


def test_default_limits_reproduce_b2_to_b4():
    for arm in ("r5", "r12", "minimal"):
        args = b3["build_parser"]().parse_args([arm, "leaf-classification", "b5-x"])
        assert b3["resolve_limits"](args, None) == {"model_steps": 6, "worker_attempts": 3,
                                                    "wall_seconds": 900}
        assert args.sample is None
    spaceship = runpy.run_path(str(SCRIPTS / "benchmark_b2.py"))
    pilot = runpy.run_path(str(SCRIPTS / "benchmark_b2_pilot.py"))
    assert spaceship["task_instructions"]() == B2_INSTRUCTIONS
    assert pilot["task_instructions"]() == PILOT_INSTRUCTIONS
    assert spaceship["limits"]() == {"model_steps": 6, "wall_seconds": 900, "worker_seconds": 120,
                                     "cpu": 2, "memory_gib": 2, "network": "none"}
    assert pilot["limits"]() == {"model_steps": 6, "worker_attempts": 3, "wall_seconds": 900}


@pytest.mark.parametrize("competition", ["spaceship-titanic", "leaf-classification"])
def test_limit_overrides_reach_the_runner_config(competition):
    runner = "benchmark_b2.py" if competition == "spaceship-titanic" else "benchmark_b2_pilot.py"
    module = runpy.run_path(str(SCRIPTS / runner))
    live = b3["configure"](module, competition, baseline="abc123", steps=60, executions=10,
                           wall_seconds=3600)
    assert live is module["pilot"].__globals__
    limits = live["limits"]()
    assert (limits["model_steps"], limits["worker_attempts"], limits["wall_seconds"]) == (60, 10, 3600)
    assert "10 executions" in live["task_instructions"]()
    base = live["BASE"] if competition == "spaceship-titanic" else live["b2"]["BASE"]
    assert base == "abc123"
    stale = {"pilot": types.FunctionType((lambda: None).__code__, {"BASE": "x"})}
    with pytest.raises(RuntimeError, match="limit"):
        b3["configure"](stale, "spaceship-titanic", baseline="x", steps=6, executions=3,
                        wall_seconds=900)


def test_commit_arm_requires_sample_and_plan_or_commit():
    parser = b3["build_parser"]()
    with pytest.raises(SystemExit):
        parser.parse_args(["commit", "leaf-classification", "b5-x-s1", "--commit", "a" * 40])
    args = parser.parse_args(["commit", "leaf-classification", "b5-x-s2", "--commit", "a" * 40,
                              "--minimal", "--steps", "60", "--executions", "10",
                              "--wall-seconds", "3600", "--sample", "2"])
    assert (args.minimal, args.sample) == (True, 2)
    assert b3["resolve_limits"](args, None) == {"model_steps": 60, "worker_attempts": 10,
                                                "wall_seconds": 3600}
    plan = {"limits": {"model_steps": 60, "worker_attempts": 10, "wall_seconds": 3600}}
    assert b3["resolve_limits"](parser.parse_args(["commit", "leaf-classification", "b5-x-s2",
                                                   "--plan", "p", "--sample", "2"]), plan) == plan["limits"]
    with pytest.raises(ValueError, match="plan"):
        b3["resolve_limits"](parser.parse_args(["commit", "leaf-classification", "b5-x-s2", "--plan", "p",
                                                "--sample", "2", "--steps", "6"]), plan)
    b3["check_sample"]("b5-x-s2", 2)
    with pytest.raises(ValueError, match="sample"):
        b3["check_sample"]("b5-x-s1", 2)


def test_preflight_rejects_a_budget_the_runtime_would_refuse():
    runtime = pytest.importorskip("amazonia.egin_runtime")
    b3["preflight_limits"](runtime, 6, 3, 900)
    b3["preflight_limits"](runtime, 60, 10, 3600)
    with pytest.raises(ValueError, match="rejects"):
        b3["preflight_limits"](runtime, 80, 10, 3600)
    legacy = types.SimpleNamespace(EginSession=type("EginSession", (), {}))
    b3["preflight_limits"](legacy, 6, 3, 900)
    with pytest.raises(ValueError, match="default"):
        b3["preflight_limits"](legacy, 6, 10, 900)


def test_session_guard_refuses_a_different_identity():
    class Session:
        def __init__(self, store, session, selection, instructions, functions):
            self.instructions = "Full identity\n\n" + instructions

    live = {"EginSession": Session}
    checked = b3["guard_sessions"](live, "Full identity")
    live["EginSession"](None, "pilot", "route", "Task", [])
    assert checked == [hashlib.sha256(b"Full identity\n\nTask").hexdigest()]
    live = {"EginSession": Session}
    b3["guard_sessions"](live, b3["MINIMAL_INSTRUCTIONS"].decode().strip())
    with pytest.raises(RuntimeError, match="identity"):
        live["EginSession"](None, "pilot", "route", "Task", [])


def bench(tmp_path, repo):
    repo, sha = repo
    root = tmp_path / "bench"
    for part in ("public/train.csv", "private/answers.csv"):
        path = root / "data/leaf-classification/prepared" / part
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("id,value\n1,2\n", encoding="utf-8")
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    (stubs / "benchmark_b2_pilot.py").write_text(STUB_PILOT, encoding="utf-8")
    (stubs / "benchmark_b2.py").write_text("# spaceship runner stub\n", encoding="utf-8")

    def call(*argv, environment="ok", r12=None, crash=False):
        argv = [*argv, "--root", str(root), *(["--repo", str(repo)] if argv[0] != "next" else [])]
        env = {**os.environ, **({"STUB_CRASH": "1"} if crash else {})}
        return subprocess.run([sys.executable, "-I", "-c", DRIVER, str(SCRIPTS / "benchmark_b3.py"),
                               str(stubs), json.dumps(argv), json.dumps({"environment": environment, "r12": r12})],
                              capture_output=True, text=True, env=env)
    return root, sha, call


def test_planned_commit_runs_record_their_identity_and_refuse_mismatches(repo, tmp_path):
    root, sha, call = bench(tmp_path, repo)
    dirty = call("freeze", "b5-t", "--commit", sha, "--steps", "60", "--executions", "10",
                 "--wall-seconds", "3600", "--samples", "2", "--competitions", "leaf-classification")
    assert dirty.returncode == 3 and "scripts" in dirty.stdout
    frozen = call("freeze", "b5-t", "--commit", sha, "--steps", "60", "--executions", "10",
                  "--wall-seconds", "3600", "--samples", "2", "--competitions", "leaf-classification",
                  "--allow-dirty-scripts")
    assert frozen.returncode == 0, frozen.stdout + frozen.stderr
    plan = json.loads((root / "b5-plans/b5-t.json").read_text(encoding="utf-8"))
    assert [(r["variant"], r["sample"]) for r in plan["order"]] == [
        ("full", 1), ("minimal", 1), ("minimal", 2), ("full", 2)]
    assert plan["order"][0]["name"] == "b5-t-full-leaf-s1" and plan["binary_sha256"] == "e" * 64
    assert plan["limits"] == {"model_steps": 60, "worker_attempts": 10, "wall_seconds": 3600}
    assert set(plan["scripts_sha256"]) == {"benchmark_b3.py", "benchmark_b5_lib.py", "benchmark_b2.py",
                                           "benchmark_b2_pilot.py", "benchmark_b5_context.py"}
    assert "model_context" not in plan  # a source from before context ceilings were pinned has no per-route ceiling
    assert plan["scripts_clean"] is False and len(plan["scripts_commit"]) == 40
    assert set(plan["inputs"]["leaf-classification"]) == {"public", "private"}
    assert call("freeze", "b5-t", "--commit", sha, "--steps", "60", "--executions", "10",
                "--wall-seconds", "3600", "--samples", "2", "--allow-dirty-scripts").returncode == 3
    identities = {"full": FULL_IDENTITY.strip(), "minimal": b3["MINIMAL_INSTRUCTIONS"].decode().strip()}
    agents = {"full": FULL_IDENTITY.encode(), "minimal": b3["MINIMAL_INSTRUCTIONS"]}
    for variant in ("full", "minimal"):
        extra = ["--minimal"] if variant == "minimal" else []
        done = call("commit", "leaf-classification", f"b5-t-{variant}-leaf-s1", "--plan", "b5-t",
                    "--sample", "1", *extra)
        assert done.returncode == 0, done.stdout + done.stderr
        record = json.loads((root / f"runs/b5-t-{variant}-leaf-s1/b3.json").read_text(encoding="utf-8"))
        assert record["label"] == f"{variant}@{sha[:12]}" and record["plan"] == "b5-t"
        assert record["agent_instructions_sha256"] == hashlib.sha256(agents[variant]).hexdigest()
        composed = identities[variant] + "\n\nSolve the task within 10 executions."
        assert record["session_instructions_sha256"] == hashlib.sha256(composed.encode()).hexdigest()
        assert record["first_message_sha256"] == hashlib.sha256(
            composed.replace("\n", "\r\n").encode()).hexdigest()
        assert record["first_message_matches_identity"] is True
        assert record["limits"] == plan["limits"] and record["binary_sha256"] == "e" * 64
        assert record["commit"] == sha and record["evaluator_execution"] is True
        assert record["started_at"] <= record["finished_at"]
        assert (root / f"b5-intents/b5-t-{variant}-leaf-s1.json").is_file()
    again = call("commit", "leaf-classification", "b5-t-full-leaf-s1", "--plan", "b5-t", "--sample", "1")
    assert again.returncode == 3 and "exists" in again.stdout
    wrong = call("commit", "leaf-classification", "b5-t-full-leaf-s2", "--plan", "b5-t", "--sample", "2",
                 "--steps", "6")
    assert wrong.returncode == 3 and "plan" in wrong.stdout
    unplanned = call("commit", "leaf-classification", "b5-t-full-leaf-s3", "--plan", "b5-t", "--sample", "3")
    assert unplanned.returncode == 3 and "plan order" in unplanned.stdout
    (root / "data/leaf-classification/prepared/private/answers.csv").write_text("changed\n", encoding="utf-8")
    changed = call("commit", "leaf-classification", "b5-t-full-leaf-s2", "--plan", "b5-t", "--sample", "2")
    assert changed.returncode == 3 and "inputs" in changed.stdout
    assert not (root / "b5-intents/b5-t-full-leaf-s2.json").exists()


def test_duplicate_samples_are_refused_and_flagged(repo, tmp_path):
    root, sha, call = bench(tmp_path, repo)
    first = call("commit", "leaf-classification", "b5-u-a-s1", "--commit", sha, "--sample", "1")
    assert first.returncode == 0, first.stdout + first.stderr
    second = call("commit", "leaf-classification", "b5-u-b-s1", "--commit", sha, "--sample", "1")
    assert second.returncode == 3 and "Duplicate" in second.stdout
    intent = json.loads((root / "b5-intents/b5-u-a-s1.json").read_text(encoding="utf-8"))
    (root / "b5-intents/b5-u-c-s1.json").write_text(json.dumps(intent), encoding="utf-8")
    group, = b3["summarize"](root, "b5-u-")
    assert group["duplicates"] == 1 and group["crashed"] == 1 and group["valid"] == 1


def write_run(runs, name, b3_record, result, *, tamper=False):
    run = runs / name
    run.mkdir(parents=True)
    (run / "result.json").write_text(json.dumps(result), encoding="utf-8")
    digest = hashlib.sha256((run / "result.json").read_bytes()).hexdigest()
    (run / "checkpoint.json").write_text(json.dumps({"result_sha256": "0" * 64 if tamper else digest}),
                                         encoding="utf-8")
    if b3_record is not None:
        (run / "b3.json").write_text(json.dumps(b3_record), encoding="utf-8")


def test_summarize_pairs_samples_without_paths_or_answers(tmp_path, capsys):
    runs = tmp_path / "runs"
    sha = "c" * 40
    for variant in ("full", "minimal"):
        for sample in (1, 2):
            valid = not (variant == "full" and sample == 2)
            write_run(runs, f"b5-t-{variant}-leaf-s{sample}",
                      {"arm": "commit", "variant": variant, "commit": sha, "sample": sample, "plan": "p",
                       "competition": "leaf-classification", "runtime_file": str(tmp_path / "x.py"),
                       "binary_sha256": "e" * 64 if sample == 1 else "f" * 64},
                      {"config": {"competition": "leaf-classification", "private_hashes": {"answers.csv": "f" * 64}},
                       "wall_seconds": 100.0 + sample, "model_status": "running",
                       "model_stats": {"model_calls": 60}, "evaluator_execution": sample == 2,
                       "report": {"score": 0.1 * sample, "valid_submission": True, "above_median": sample == 1}
                       if valid else {"error": "ValueError: bad file " + str(tmp_path)}},
                      tamper=variant == "minimal" and sample == 2)
    write_run(runs, "b5-t-full-spaceship-s1",
              {"arm": "commit", "variant": "full", "commit": sha, "sample": 1, "plan": "p",
               "competition": "spaceship-titanic"}, None)
    (runs / "b5-t-full-spaceship-s1/result.json").unlink()
    write_run(runs, "b3-r5-leaf", {"arm": "r5"}, {"config": {}, "report": None})
    groups = b3["summarize"](tmp_path, "b5-t-")
    leaf = {g["arm"]: g for g in groups if g["competition"] == "leaf-classification"}
    full, minimal = leaf["full@" + sha[:12]], leaf["minimal@" + sha[:12]]
    assert full["plan"] == "p" and full["samples"] == [1, 2] and full["valid"] == 1
    assert full["scores"] == [0.1, None] and full["above_median"] == [True, None]
    assert full["model_calls"] == [60, 60] and full["evaluator_execution"] == [False, True]
    assert full["wall_seconds"] == [101.0, 102.0] and full["model_status"] == ["running", "running"]
    assert minimal["valid"] == 2 and minimal["receipt_mismatch"] == 1 and "binary" in minimal["mixed"]
    spaceship = [g for g in groups if g["competition"] == "spaceship-titanic"]
    assert spaceship and spaceship[0]["crashed"] == 1
    assert all(g["arm"] != "r5" for g in groups)
    assert b3["main"](["summarize", "b5-t-", "--root", str(tmp_path)]) is None
    printed = capsys.readouterr().out
    assert "leaf-classification" in printed and "minimal@" + sha[:12] in printed and "mixed: binary" in printed
    assert str(tmp_path) not in printed and "answers" not in printed and "ValueError" not in printed
    with pytest.raises(ValueError):
        b3["summarize"](tmp_path, "../runs")


def test_summarize_counts_crashed_runs_from_intents(tmp_path):
    intents = tmp_path / "b5-intents"
    intents.mkdir()
    for name, sample in (("b5-c-full-leaf-s1", 1), ("b5-c-full-leaf-s2", 2)):
        (intents / (name + ".json")).write_text(json.dumps(
            {"arm": "commit", "variant": "full", "label": "full@" + "d" * 12, "commit": "d" * 40,
             "competition": "leaf-classification", "sample": sample, "plan": "c", "started_at": 1.0}),
            encoding="utf-8")
    (tmp_path / "runs/b5-c-full-leaf-s2").mkdir(parents=True)
    group, = b3["summarize"](tmp_path, "b5-c-")
    assert (group["runs"], group["crashed"], group["valid"]) == (2, 2, 0)
    assert "2 crashed" in b3["render"]([group])


def test_environment_preflight_reports_each_missing_piece(tmp_path):
    image, route, mle = "sha256:" + "1" * 64, "byok:route|model", "2" * 40
    mlebench = types.SimpleNamespace(__file__=str(tmp_path / "mle-bench/mlebench/__init__.py"))

    def make(docker_ok=True, revision=mle, settings_error=None):
        def run(command, **kwargs):
            if command[0] == "git":
                return types.SimpleNamespace(returncode=0, stdout=revision + "\n", stderr="")
            return types.SimpleNamespace(returncode=0 if docker_ok else 1,
                                         stdout=image + "\n" if docker_ok else "", stderr="")

        def model_settings(selection):
            assert selection == route
            if settings_error:
                raise settings_error
            return {}, {}
        return run, types.SimpleNamespace(model_settings=model_settings)

    live = {"b2": {"IMAGE": image, "ROUTE": route, "MLE": mle}}
    run, runtime = make()
    b3["preflight_environment"](live, runtime, Path("docker"), run=run, importer=lambda name: mlebench)
    b3["preflight_environment"]({"IMAGE": image, "ROUTE": route, "MLE": mle}, runtime, Path("docker"),
                                run=run, importer=lambda name: mlebench)
    for kwargs, message in (({"docker_ok": False}, "Docker"), ({"revision": "3" * 40}, "MLE-bench"),
                            ({"settings_error": RuntimeError("Configure the key")}, "route")):
        run, runtime = make(**kwargs)
        with pytest.raises(RuntimeError, match=message):
            b3["preflight_environment"](live, runtime, Path("docker"), run=run, importer=lambda name: mlebench)

    def missing(name):
        raise ImportError(name)
    run, runtime = make()
    with pytest.raises(RuntimeError, match="MLE-bench"):
        b3["preflight_environment"](live, runtime, Path("docker"), run=run, importer=missing)


def test_environment_failure_leaves_no_intent(repo, tmp_path):
    root, sha, call = bench(tmp_path, repo)
    failed = call("commit", "leaf-classification", "b5-e-full-leaf-s1", "--commit", sha, "--sample", "1",
                  environment="fail")
    assert failed.returncode == 3 and "Environment preflight failed" in failed.stdout
    assert not (root / "b5-intents/b5-e-full-leaf-s1.json").exists() and not (root / "runs").exists()


def freeze_one(call, sha, name="b5-t"):
    frozen = call("freeze", name, "--commit", sha, "--steps", "60", "--executions", "10", "--wall-seconds",
                  "3600", "--samples", "1", "--competitions", "leaf-classification", "--allow-dirty-scripts")
    assert frozen.returncode == 0, frozen.stdout + frozen.stderr
    return frozen


def test_next_and_plan_order(repo, tmp_path):
    root, sha, call = bench(tmp_path, repo)
    freeze_one(call, sha)
    upcoming = call("next", "b5-t")
    assert upcoming.stdout.strip() == "commit leaf-classification b5-t-full-leaf-s1 --plan b5-t --sample 1"
    early = call("commit", "leaf-classification", "b5-t-minimal-leaf-s1", "--plan", "b5-t", "--sample", "1",
                 "--minimal")
    assert early.returncode == 3 and "earlier" in early.stdout
    forced = call("commit", "leaf-classification", "b5-t-minimal-leaf-s1", "--plan", "b5-t", "--sample", "1",
                  "--minimal", "--out-of-order")
    assert forced.returncode == 0, forced.stdout + forced.stderr
    intent = json.loads((root / "b5-intents/b5-t-minimal-leaf-s1.json").read_text(encoding="utf-8"))
    assert intent["out_of_order"] is True
    assert call("next", "b5-t").stdout.strip().split()[2] == "b5-t-full-leaf-s1"
    assert call("commit", "leaf-classification", "b5-t-full-leaf-s1", "--plan", "b5-t", "--sample", "1").returncode == 0
    assert call("next", "b5-t").stdout.strip() == "complete"


def test_crashed_planned_run_is_replaced_once_with_a_retry_name(repo, tmp_path):
    root, sha, call = bench(tmp_path, repo)
    freeze_one(call, sha)
    crashed = call("commit", "leaf-classification", "b5-t-full-leaf-s1", "--plan", "b5-t", "--sample", "1",
                   crash=True)
    assert crashed.returncode == 3 and "stub runner crashed" in crashed.stdout
    assert call("commit", "leaf-classification", "b5-t-minimal-leaf-s1", "--plan", "b5-t", "--sample", "1",
                "--minimal").returncode == 0
    assert "--replaces b5-t-full-leaf-s1" in call("next", "b5-t").stderr
    replace = ["commit", "leaf-classification", "b5-t-full-leaf-s1-r1", "--plan", "b5-t", "--sample", "1",
               "--replaces", "b5-t-full-leaf-s1", "--reason", "stub crash"]
    assert "reason" in call(*replace[:-2]).stdout
    wrong = call("commit", "leaf-classification", "b5-t-full-leaf-s1-r2", *replace[3:])
    assert wrong.returncode == 3 and "-r1" in wrong.stdout
    done = call("commit", "leaf-classification", "b5-t-minimal-leaf-s1-r1", "--plan", "b5-t", "--sample", "1",
                "--minimal", "--replaces", "b5-t-minimal-leaf-s1", "--reason", "x")
    assert done.returncode == 3 and "result" in done.stdout
    lock = root / "locks/b5-t-full-leaf-s1.lock"
    lock.parent.mkdir(exist_ok=True)
    with lock.open("w+b", buffering=0) as handle:
        handle.write(b"\0")
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        held = call(*replace)
        if os.name == "nt":
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    assert held.returncode == 3 and "lock" in held.stdout
    replaced = call(*replace)
    assert replaced.returncode == 0, replaced.stdout + replaced.stderr
    record = json.loads((root / "b5-intents/reconciled/b5-t-full-leaf-s1.json").read_text(encoding="utf-8"))
    assert record["replacement"] == "b5-t-full-leaf-s1-r1" and record["reason"] == "stub crash"
    assert record["time"] > 0
    intent = json.loads((root / "b5-intents/b5-t-full-leaf-s1-r1.json").read_text(encoding="utf-8"))
    assert intent["replaces"] == "b5-t-full-leaf-s1"
    again = call("commit", "leaf-classification", "b5-t-full-leaf-s1-r2", *replace[3:])
    assert again.returncode == 3 and "already replaced" in again.stdout
    full = next(g for g in b3["summarize"](root, "b5-t-") if g["arm"].startswith("full"))
    assert (full["runs"], full["replaced"], full["crashed"], full["valid"], full["duplicates"]) == (1, 1, 0, 1, 0)
    assert "1 replaced" in b3["render"]([full])
    assert call("next", "b5-t").stdout.strip() == "complete"


def test_freeze_like_allows_only_commit_and_binary_changes(repo, tmp_path):
    root, sha, call = bench(tmp_path, repo)
    freeze_one(call, sha)
    (repo[0] / "src/amazonia/__init__.py").write_text("# second\n", encoding="utf-8")
    git(repo[0], "commit", "-q", "-am", "second")
    second = git(repo[0], "rev-parse", "HEAD")
    like = call("freeze", "b5-after", "--like", "b5-t", "--commit", second, "--allow-dirty-scripts")
    assert like.returncode == 0, like.stdout + like.stderr
    assert "commit" in json.loads(like.stdout.strip().splitlines()[-1])["differences_from_like"]
    plan = json.loads((root / "b5-plans/b5-after.json").read_text(encoding="utf-8"))
    assert plan["limits"]["model_steps"] == 60 and plan["order"][0]["name"] == "b5-after-full-leaf-s1"
    differs = call("freeze", "b5-other", "--like", "b5-t", "--commit", second, "--steps", "6",
                   "--allow-dirty-scripts")
    assert differs.returncode == 3 and "limits" in differs.stdout
    (tmp_path / "stubs/benchmark_b2.py").write_text("# changed runner stub\n", encoding="utf-8")
    scripts = call("freeze", "b5-new", "--like", "b5-t", "--commit", second, "--allow-dirty-scripts")
    assert scripts.returncode == 3 and "scripts_sha256" in scripts.stdout
    other = call("freeze", "b5-new", "--like", "b5-t", "--commit", second, "--allow-dirty-scripts",
                 "--new-scripts", "benchmark_b3.py", "benchmark_b5_context.py")
    assert other.returncode == 3 and "scripts_sha256" in other.stdout  # the runner change is not named
    alone = call("freeze", "b5-new", "--commit", second, "--allow-dirty-scripts", "--steps", "60",
                 "--executions", "10", "--wall-seconds", "3600", "--samples", "1",
                 "--new-scripts", "benchmark_b2.py")
    assert alone.returncode == 3 and "--like" in alone.stdout
    allowed = call("freeze", "b5-new", "--like", "b5-t", "--commit", second, "--allow-dirty-scripts",
                   "--new-scripts", "benchmark_b2.py")
    assert allowed.returncode == 0, allowed.stdout + allowed.stderr
    assert "scripts_sha256" in json.loads(allowed.stdout.strip().splitlines()[-1])["differences_from_like"]


def test_r12_and_minimal_arms_use_the_r12_commit(repo, tmp_path):
    root, sha, call = bench(tmp_path, repo)
    for arm, name in (("r12", "b5-r12-leaf"), ("minimal", "b5-min-leaf")):
        done = call(arm, "leaf-classification", name, r12=sha)
        assert done.returncode == 0, done.stdout + done.stderr
        record = json.loads((root / "runs" / name / "b3.json").read_text(encoding="utf-8"))
        assert record["label"] == arm and record["commit"] == sha
        assert record["baseline"] == (sha if arm == "r12" else "minimal-instructions-r12")
        assert Path(record["runtime_file"]).resolve().is_relative_to((root / ("src-" + sha[:12])).resolve())
        identity = FULL_IDENTITY.encode() if arm == "r12" else b3["MINIMAL_INSTRUCTIONS"]
        assert record["agent_instructions_sha256"] == hashlib.sha256(identity).hexdigest()
        assert record["first_message_matches_identity"] is True
    assert (root / ("minimal-agent-" + sha[:12]) / "instructions.md").is_file()


def test_summarize_flags_early_stops_and_unverified_identity(tmp_path):
    runs = tmp_path / "runs"
    base = {"arm": "commit", "variant": "full", "commit": "a" * 40, "competition": "leaf-classification",
            "plan": "p", "session_identity_checked": True, "first_message_matches_identity": True}
    good = {"config": {}, "model_status": "running", "summary": "TurnBudgetExhausted: budget",
            "model_stats": {"model_calls": 60}, "report": {"score": 0.3, "valid_submission": True}}
    write_run(runs, "b5-f-s1", {**base, "sample": 1}, good)
    write_run(runs, "b5-f-s2", {**base, "sample": 2}, {**good, "model_stats": {}})
    write_run(runs, "b5-f-s3", {**base, "sample": 3}, {**good, "summary": "Blocked: Egin stopped"})
    write_run(runs, "b5-f-s4", {**base, "sample": 4, "first_message_matches_identity": False}, good)
    write_run(runs, "b5-f-s5", {**base, "sample": 5, "session_identity_checked": False}, good)
    legacy = {**good, "summary": "Blocked: Egin turn budget exhausted; checkpoint preserved"}
    write_run(runs, "b5-f-s6", {**base, "sample": 6}, legacy)  # older benchmark formats end a used-up budget this way
    group, = b3["summarize"](tmp_path, "b5-f-")
    assert group["flags"] == ["ok", "no_model_call", "stopped_early", "unverified", "unverified", "ok"]
    # valid stays the official grader count; only unverified arm identity is excluded.
    assert (group["valid"], group["no_model_call"], group["stopped_early"], group["unverified"],
            group["runs"]) == (4, 1, 1, 2, 6)
    printed = b3["render"]([group])
    assert "1 no_model_call" in printed and "1 stopped_early" in printed
    assert "2 identity unverified" in printed


def test_an_invalid_graded_submission_is_reported_not_raised():
    """mlebench grades an invalid submission with score None; the run must record it, not crash."""
    spaceship = runpy.run_path(str(SCRIPTS / "benchmark_b2.py"))
    invalid = types.SimpleNamespace(score=None, valid_submission=False, above_median=False,
                                    bronze_medal=False)
    assert spaceship["official_report"](invalid) == {"score": None, "valid_submission": False,
                                                     "above_median": False, "bronze_medal": False}
    graded = types.SimpleNamespace(score=0.5, valid_submission=True, above_median=1, bronze_medal=0)
    assert spaceship["official_report"](graded) == {"score": 0.5, "valid_submission": True,
                                                    "above_median": True, "bronze_medal": False}
    pilot = (SCRIPTS / "benchmark_b2_pilot.py").read_text(encoding="utf-8")
    assert "float(official.score)" not in pilot and 'b2["official_report"](official)' in pilot


def test_first_message_digest_ignores_the_per_step_egin_workspace():
    """Egin names a new temp workspace each step; it must not make runs of one arm look mixed."""
    line = "Task\nWorking directory: \\\\?\\C:\\Temp\\amazonia-egin-{}\\workspace. Commands run there.\n"
    digest = b3["first_message_digest"]
    assert digest(line.format("wrsvfxev")) == digest(line.format("x0fxrsg3"))
    assert digest(line.format("wrsvfxev")) != digest(line.format("wrsvfxev").replace("Task", "Other"))
    assert digest(None) is None


# the run store behavior: the run store carries the NaviGator model_contexts record ----------------------------

ROUTE = "byok:chat-completions:https://api.navigator.ai.ufl.edu/v1|nemotron-3-super-120b-a12b"
CONTEXT_STORAGE = '''import hashlib
import json
from pathlib import Path


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode("utf-8")).hexdigest()


class Store:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def path(self, category, key):
        return self.root / category / (key + ".json")

    def get(self, category, key, default=None):
        path = self.path(category, key)
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else default

    def put(self, category, key, value):
        self.path(category, key).parent.mkdir(parents=True, exist_ok=True)
        self.path(category, key).write_text(json.dumps(value), encoding="utf-8")
'''
# Same contract as src/amazonia/route_context.py; the GET is replaced by a counted fake report.
CONTEXT_RC = '''import os
from pathlib import Path
from .storage import digest

ROUTE = "%s"
CEILINGS = {ROUTE: 131072}
OUTPUT_LIMITS = {ROUTE: 8192}
CATEGORY, PIN, OUTPUT_PIN = "model_contexts", "context_ceiling", "output_limit"


def stored_record(store, selection):
    row = store.get(CATEGORY, digest(selection), {})
    return row if isinstance(row, dict) and row.get("selection") == selection else {}


def observe(store, selection):
    with Path(os.environ["FAKE_PROBES"]).open("a", encoding="utf-8") as handle:
        handle.write("GET /models\\n")
    row = {"selection": selection, "reported_context": int(os.environ.get("FAKE_REPORTED", "262144")),
           "reported_field": "max_input_tokens", "observed_at": 1.0}
    store.put(CATEGORY, digest(selection), row)
    return {"status": "reported", **row}


def session_settings(store, selection, state, settings):
    ceiling = CEILINGS.get(selection)
    if ceiling is None or (stored_record(store, selection).get("reported_context") or 0) < ceiling:
        ceiling = 32768
    pins = {}
    if state is None and selection in CEILINGS:
        pins[PIN] = ceiling
    if state is None and selection in OUTPUT_LIMITS:
        pins[OUTPUT_PIN] = OUTPUT_LIMITS[selection]
    return settings, pins
''' % ROUTE
CONTEXT_PILOT = STUB_PILOT.replace(
    'from amazonia.egin_runtime import EginSession\n',
    'from amazonia.egin_runtime import EginSession\nfrom amazonia.route_context import session_settings\n'
    'from amazonia.storage import Store\n').replace(
    '    agent = EginSession(None, "pilot", "route", task_instructions(), [])\n',
    '    store = Store(run / "state")\n'
    '    agent = EginSession(store, "pilot", "%s", task_instructions(), [])\n'
    '    pins = {} if os.environ.get("STUB_DROP_PINS") else session_settings(store, "%s", None, {})[1]\n'
    % (ROUTE, ROUTE)).replace(
    'json.dumps({"messages": [first]})', 'json.dumps({"messages": [first], **pins})')


@pytest.fixture
def context_bench(repo, tmp_path, monkeypatch):
    source, _ = repo
    package = source / "src/amazonia"
    (package / "storage.py").write_text(CONTEXT_STORAGE, encoding="utf-8")
    (package / "route_context.py").write_text(CONTEXT_RC, encoding="utf-8")
    git(source, "add", "-A")
    git(source, "commit", "-q", "-m", "route context")
    root, sha, call = bench(tmp_path, (source, git(source, "rev-parse", "HEAD")))
    (tmp_path / "stubs/benchmark_b2_pilot.py").write_text(CONTEXT_PILOT, encoding="utf-8")
    probes = tmp_path / "probes.log"
    monkeypatch.setenv("FAKE_PROBES", str(probes))
    return root, sha, call, probes


def test_freeze_probes_once_and_every_run_store_carries_the_record(context_bench):
    root, sha, call, probes = context_bench
    freeze_one(call, sha)
    assert probes.read_text(encoding="utf-8").count("GET") == 1
    plan = json.loads((root / "b5-plans/b5-t.json").read_text(encoding="utf-8"))
    context = plan["model_context"]
    assert context["pins"] == {"context_ceiling": 131072, "output_limit": 8192}
    assert context["selection"] == ROUTE and context["record"]["reported_context"] == 262144
    key = hashlib.sha256(json.dumps(ROUTE, sort_keys=True).encode()).hexdigest()
    for variant in ("full", "minimal"):  # both arms run the same non-Home EginSession route
        done = call("commit", "leaf-classification", f"b5-t-{variant}-leaf-s1", "--plan", "b5-t", "--sample",
                    "1", *(["--minimal"] if variant == "minimal" else []))
        assert done.returncode == 0, done.stdout + done.stderr
        run = root / "runs" / f"b5-t-{variant}-leaf-s1"
        stored = json.loads((run / "state/model_contexts" / (key + ".json")).read_text(encoding="utf-8"))
        assert stored == context["record"]
        record = json.loads((run / "b3.json").read_text(encoding="utf-8"))
        assert record["checkpoint_pins"] == context["pins"] == record["model_context_pins"]
    assert probes.read_text(encoding="utf-8").count("GET") == 1  # runs never probe


def test_freeze_refuses_a_report_below_the_ceiling(context_bench, monkeypatch):
    root, sha, call, _ = context_bench
    monkeypatch.setenv("FAKE_REPORTED", "32768")
    refused = call("freeze", "b5-t", "--commit", sha, "--steps", "60", "--executions", "10", "--wall-seconds",
                   "3600", "--samples", "1", "--competitions", "leaf-classification", "--allow-dirty-scripts")
    assert refused.returncode == 3 and "32768" in refused.stdout
    assert not (root / "b5-plans/b5-t.json").exists()


def test_missing_ceiling_trips_before_the_intent_and_any_model_call(context_bench):
    root, sha, call, _ = context_bench
    freeze_one(call, sha)
    path = root / "b5-plans/b5-t.json"
    plan = json.loads(path.read_text(encoding="utf-8"))
    without = {k: v for k, v in plan.items() if k != "model_context"}
    path.write_text(json.dumps(without), encoding="utf-8")
    missing = call("commit", "leaf-classification", "b5-t-full-leaf-s1", "--plan", "b5-t", "--sample", "1")
    assert missing.returncode == 3 and "model_contexts" in missing.stdout
    plan["model_context"]["record"] = {}
    path.write_text(json.dumps(plan), encoding="utf-8")
    empty = call("commit", "leaf-classification", "b5-t-full-leaf-s1", "--plan", "b5-t", "--sample", "1")
    assert empty.returncode == 3 and "32768" in empty.stdout
    assert not (root / "b5-intents/b5-t-full-leaf-s1.json").exists() and not (root / "runs").exists()


def test_a_checkpoint_without_the_pins_fails_the_run(context_bench, monkeypatch):
    root, sha, call, _ = context_bench
    freeze_one(call, sha)
    monkeypatch.setenv("STUB_DROP_PINS", "1")
    done = call("commit", "leaf-classification", "b5-t-full-leaf-s1", "--plan", "b5-t", "--sample", "1")
    assert done.returncode == 3 and "Run checkpoint pinned" in done.stdout
    record = json.loads((root / "runs/b5-t-full-leaf-s1/b3.json").read_text(encoding="utf-8"))
    assert record["checkpoint_pins"] == {"context_ceiling": None, "output_limit": None}
    assert record["context_pins_ok"] is False
    group, = b3["summarize"](root, "b5-t-")
    assert group["flags"] == ["wrong_context"] and group["wrong_context"] == 1 and group["valid"] == 0
    assert "1 wrong context pins" in b3["render"]([group])


def test_good_pins_are_recorded_ok_and_a_second_freeze_of_the_name_makes_no_get(context_bench):
    root, sha, call, probes = context_bench
    freeze_one(call, sha)
    assert call("commit", "leaf-classification", "b5-t-full-leaf-s1", "--plan", "b5-t", "--sample",
                "1").returncode == 0
    record = json.loads((root / "runs/b5-t-full-leaf-s1/b3.json").read_text(encoding="utf-8"))
    assert record["context_pins_ok"] is True
    group = next(g for g in b3["summarize"](root, "b5-t-") if g["arm"].startswith("full"))
    assert group["flags"] == ["ok"] and group["valid"] == 1
    (root / "b5-plans/b5-t.json").unlink()  # simulate a freeze that failed after its GET
    again = call("freeze", "b5-t", "--commit", sha, "--steps", "60", "--executions", "10", "--wall-seconds",
                 "3600", "--samples", "1", "--competitions", "leaf-classification", "--allow-dirty-scripts")
    assert again.returncode == 3 and "b5-model-contexts" in again.stdout
    assert probes.read_text(encoding="utf-8").count("GET") == 1


def test_unplanned_run_at_a_ceiling_source_warns(context_bench):
    root, sha, call, probes = context_bench
    done = call("commit", "leaf-classification", "b5-u-full-leaf-s1", "--commit", sha, "--sample", "1")
    assert done.returncode == 0 and "32,768" in done.stderr
    assert not probes.exists()


def test_session_guard_binds_store_and_selection_by_name():
    class Session:
        def __init__(self, store, session, selection, instructions, functions):
            self.instructions = "Full identity\n\n" + instructions

    seen = []
    live = {"EginSession": Session}
    b3["guard_sessions"](live, "Full identity", before=lambda store, selection: seen.append((store, selection)))
    live["EginSession"]("S", "pilot", instructions="Task", functions=[], selection="route")
    assert seen == [("S", "route")]


def test_context_check_uses_the_real_route_context(tmp_path, monkeypatch):
    from amazonia import route_context, storage
    # B5 plans measure the phase-3 source, whose table capped NaviGator at 131072 (the reported ceiling later increased).
    monkeypatch.setitem(route_context.CEILINGS, ROUTE, 131072)
    ctx = b3["ctx"]
    assert ctx.ROUTE == route_context.NAVIGATOR_NEMOTRON and ctx.applies(route_context)
    assert (route_context.PIN, route_context.OUTPUT_PIN) == tuple(ctx.EXPECTED)
    assert route_context.OUTPUT_LIMITS[ROUTE] == ctx.EXPECTED["output_limit"]
    record = {"selection": ROUTE, "reported_context": 262144, "reported_field": "max_input_tokens",
              "observed_at": 1.0}
    context = {"selection": ROUTE, "record": record, "pins": dict(ctx.EXPECTED)}
    store = storage.Store(tmp_path / "run")
    assert ctx.check_new_session(route_context, storage, context, store=store) == ctx.EXPECTED
    assert route_context.observed(store, ROUTE) == 262144  # written where observe writes it
    for broken in ({}, {**record, "reported_context": 32768}):
        with pytest.raises(RuntimeError, match="32768"):
            ctx.check_new_session(route_context, storage, {**context, "record": broken}, folder=tmp_path)
    with pytest.raises(RuntimeError, match="route"):
        ctx.check_new_session(route_context, storage, context, store=store, selection="other")
    with pytest.raises(RuntimeError, match="Run checkpoint"):
        ctx.check_checkpoint({"context_ceiling": 32768, "output_limit": 8192}, context)
    assert ctx.check_checkpoint({"context_ceiling": 131072, "output_limit": 8192}, context) == ctx.EXPECTED
