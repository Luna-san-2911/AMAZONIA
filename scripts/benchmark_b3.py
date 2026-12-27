"""Matched release, commit and minimal-instruction ablations on frozen B2 tasks (B3-B5)."""
import argparse
import importlib
import importlib.util
import inspect
import json
from pathlib import Path
import re
import runpy
import subprocess
import sys
import time
from types import SimpleNamespace
from zipfile import ZipFile

ROOT = Path.home() / "AMAZONIA-bench"
REPO = Path(__file__).resolve().parents[1]
SCRIPTS = Path(__file__).resolve().parent
DOCKER = Path("C:/Program Files/Docker/Docker/resources/bin/docker.exe")
R5 = "a4f81412a94b67624d8bd219b8c465805e85130c"
R5_ARCHIVE_SHA256 = "a0c8cfdf5efeb45f527a6f5e2bac26b05c0b9792816af33a2b87bd74ba46b430"
R12 = "00d482f05e3257458f44c4b7b6b6e5e231cb0b30"
COMPETITIONS = ("spaceship-titanic", "spooky-author-identification",
                "leaf-classification", "random-acts-of-pizza",
                "nomad2018-predict-transparent-conductors")
SHORT = dict(zip(COMPETITIONS, ("spaceship", "spooky", "leaf", "pizza", "nomad")))
# Defaults reproduce B2-B4: six model steps, three executions, a 900-second turn.
STEPS, EXECUTIONS, WALL_SECONDS = 6, 3, 900
MINIMAL_INSTRUCTIONS = b"You are a coding agent. Follow the task and use only the supplied tools.\n"
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,80}")
LIB_PATH = Path(__file__).with_name("benchmark_b5_lib.py")
CONTEXT_PATH = Path(__file__).with_name("benchmark_b5_context.py")


def _load_lib(path=LIB_PATH):
    # Loaded by path: `python -I` keeps the scripts folder off sys.path.
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


lib = _load_lib()
ctx = _load_lib(CONTEXT_PATH)
extract_commit, load_runtime, summarize, render = (lib.extract_commit, lib.load_runtime,
                                                   lib.summarize, lib.render)
_sha256, _file_sha256, _read = lib.sha256, lib.file_sha256, lib.read_json


# Arm configuration ---------------------------------------------------------------------------

def minimal_agent(agent, packaged, *, wait=60.0):
    """Copy the packaged agent settings and replace only instructions.md, under a lock."""
    with lib.exclusive(agent.parent / "locks" / (agent.name + ".lock"), wait):
        agent.mkdir(exist_ok=True)
        (agent / "connections").mkdir(exist_ok=True)
        for name in ("agent.toml", "connections/amazonia.toml"):
            dest = agent / name
            content = (packaged / name).read_bytes()
            if dest.exists() and dest.read_bytes() != content:
                raise RuntimeError("Minimal agent configuration changed")
            dest.write_bytes(content)
        instructions = agent / "instructions.md"
        if instructions.exists() and instructions.read_bytes() != MINIMAL_INSTRUCTIONS:
            raise RuntimeError("Minimal instruction changed")
        instructions.write_bytes(MINIMAL_INSTRUCTIONS)
    return agent


def preflight_limits(runtime, steps, executions, wall_seconds):
    """Refuse before creating a run if the selected runtime would reject the turn budget."""
    check = getattr(getattr(runtime, "EginSession", None), "_validate_turn", None)
    if check is None:
        if (steps, executions, wall_seconds) != (STEPS, EXECUTIONS, WALL_SECONDS):
            raise ValueError("This runtime has no turn validator; only the default limits are allowed")
        return
    probe = SimpleNamespace(local_session=False, home_chat=False, review_steering=None)
    try:
        check(probe, "Preflight", wall_seconds, steps, None, False)
    except ValueError as exc:
        raise ValueError(f"The selected runtime rejects {steps} steps or {wall_seconds} s: {exc}") from exc


def preflight_environment(live, runtime, docker, *, run=subprocess.run, importer=importlib.import_module):
    """Check Docker image, model route credential and MLE-bench revision; no model call."""
    pins = live if "IMAGE" in live else live["b2"]
    problems = []
    try:
        image = run([str(docker), "--context", "desktop-linux", "image", "inspect", "--format", "{{.Id}}",
                     pins["IMAGE"]], capture_output=True, text=True, timeout=60, check=False)
        if image.returncode or image.stdout.strip() != pins["IMAGE"]:
            problems.append("Docker Desktop is not running or the pinned image is missing")
    except (OSError, subprocess.TimeoutExpired):
        problems.append("Docker Desktop is not reachable")
    try:
        runtime.model_settings(pins["ROUTE"])
    except Exception as exc:  # Blocked from a missing credential or route; no secret in the message
        problems.append(f"Model route is not configured ({type(exc).__name__}: {exc})")
    try:
        checkout = Path(importer("mlebench").__file__).resolve().parents[1]
        revision = run(["git", "-C", str(checkout), "rev-parse", "HEAD"], capture_output=True, text=True,
                       timeout=60, check=False).stdout.strip()
        if revision != pins["MLE"]:
            problems.append("MLE-bench revision differs from the pinned revision")
    except (ImportError, OSError, subprocess.TimeoutExpired):
        problems.append("MLE-bench is not importable")
    if problems:
        raise RuntimeError("Environment preflight failed: " + "; ".join(problems))


def resolve_limits(args, plan):
    defaults = plan["limits"] if plan else {"model_steps": STEPS, "worker_attempts": EXECUTIONS,
                                            "wall_seconds": WALL_SECONDS}
    chosen = {"model_steps": args.steps, "worker_attempts": args.executions,
              "wall_seconds": args.wall_seconds}
    for key, value in chosen.items():
        if value is None:
            chosen[key] = defaults[key]
        elif plan and value != defaults[key]:
            raise ValueError("Limit differs from the frozen plan: " + key)
    return chosen


def configure(module, competition, *, baseline, steps, executions, wall_seconds):
    """Set the runner's module-level baseline and limits; return its live globals."""
    live = module["pilot"].__globals__
    missing = [k for k in ("MAX_STEPS", "MAX_EXECUTIONS", "WALL_SECONDS", "limits") if k not in live]
    if missing:
        raise RuntimeError("Runner has no configurable limit: " + ", ".join(missing))
    live.update(MAX_STEPS=steps, MAX_EXECUTIONS=executions, WALL_SECONDS=wall_seconds)
    (live if competition == "spaceship-titanic" else live["b2"])["BASE"] = baseline
    return live


def frozen_context():
    """(route_context, storage) of the frozen source, or (None, None) before R38 P3.1."""
    try:
        found = importlib.util.find_spec("amazonia.route_context")
    except ModuleNotFoundError:
        found = None
    if found is None:
        return None, None
    return importlib.import_module("amazonia.route_context"), importlib.import_module("amazonia.storage")


def guard_sessions(live, identity, before=None):
    """Wrap the runner's EginSession so a session with another identity cannot start.

    `before(store, selection)` runs before the session exists (it writes the plan's
    model_contexts record into the run store and checks the pins a new checkpoint gets)."""
    real = live.get("EginSession")
    if real is None or not identity:
        raise RuntimeError("Runner has no EginSession to guard")
    checked = []

    def guarded(*args, **kwargs):
        if before is not None:
            bound = inspect.signature(real).bind(*args, **kwargs)
            before(bound.arguments["store"], bound.arguments["selection"])
        agent = real(*args, **kwargs)
        composed = getattr(agent, "instructions", None)
        if not isinstance(composed, str) or not composed.startswith(identity):
            raise RuntimeError("Egin session identity differs from the selected arm")
        checked.append(_sha256(composed.encode("utf-8")))
        return agent
    live["EginSession"] = guarded
    return checked


def check_sample(name, sample):
    if sample is not None and not re.search(rf"-s{sample}(-r\d+)?$", name):
        raise ValueError(f"Run name must end with -s{sample} (or -s{sample}-r<k>) for sample {sample}")


def input_digests(root, competition):
    prepared = root / "data" / competition / "prepared"
    return {"public": lib.tree_digest(prepared / "public"), "private": lib.tree_digest(prepared / "private")}


SCRIPT_NAMES = ("benchmark_b3.py", "benchmark_b5_lib.py", "benchmark_b2.py", "benchmark_b2_pilot.py",
                "benchmark_b5_context.py")


def script_digests(scripts):
    return {"benchmark_b3.py": _file_sha256(Path(__file__)), "benchmark_b5_lib.py": _file_sha256(LIB_PATH),
            "benchmark_b2.py": _file_sha256(scripts / "benchmark_b2.py"),
            "benchmark_b2_pilot.py": _file_sha256(scripts / "benchmark_b2_pilot.py"),
            "benchmark_b5_context.py": _file_sha256(CONTEXT_PATH)}


def binary_sha(runtime):
    storage = importlib.import_module("amazonia.storage")
    return runtime.verified_binary(storage.Store(Path.home() / ".amazonia"))[1]


# Plans --------------------------------------------------------------------------------------

def plan_order(name, competitions, samples):
    order, index = [], 0
    for sample in range(1, samples + 1):
        for competition in competitions:
            variants = ("full", "minimal") if index % 2 == 0 else ("minimal", "full")
            order += [{"name": f"{name}-{variant}-{SHORT[competition]}-s{sample}", "competition": competition,
                       "variant": variant, "sample": sample} for variant in variants]
            index += 1
    return order


def _plan_path(root, name):
    if not NAME.fullmatch(name or ""):
        raise ValueError("Plan name must be a plain identifier")
    return root / "b5-plans" / (name + ".json")


def load_plan(root, name):
    path = _plan_path(root, name)
    if not path.is_file():
        raise ValueError("Unknown plan: " + name)
    return json.loads(path.read_text(encoding="utf-8"))


def scripts_commit(scripts):
    """HEAD of this checkout and whether the benchmark scripts are committed there unchanged."""
    files = [Path(__file__).resolve(), LIB_PATH.resolve(), CONTEXT_PATH.resolve(),
             (scripts / "benchmark_b2.py").resolve(),
             (scripts / "benchmark_b2_pilot.py").resolve()]
    head = lib.git(REPO, "rev-parse", "HEAD").stdout.strip()
    if not all(f.is_relative_to(REPO) for f in files):
        return head, False
    status = lib.git(REPO, "status", "--porcelain", "--untracked-files=all", "--",
                     *[f.relative_to(REPO).as_posix() for f in files])
    return head, not status.returncode and not status.stdout.strip()


LIKE_FIXED = ("limits", "competitions", "samples", "scripts_sha256", "inputs")
LIKE_ALLOWED = ("commit", "source_manifest_sha256", "binary_sha256", "scripts_commit")


def freeze(args, scripts=SCRIPTS):
    """Write an immutable B5 plan: commit, limits, tasks, order, binary, scripts and inputs."""
    root = args.root.expanduser().resolve()
    path = _plan_path(root, args.name)
    if path.exists():
        raise ValueError("Plan already exists; freeze a new name")
    contexts = root / "b5-model-contexts" / args.name
    if contexts.exists():
        # A failed earlier freeze of this name may already have read the model list once.
        raise ValueError("b5-model-contexts/" + args.name + " exists from an earlier freeze; freeze a new name")
    if args.new_scripts and not args.like:
        raise ValueError("--new-scripts needs --like")
    like = load_plan(root, args.like) if args.like else None
    steps = args.steps or (like and like["limits"]["model_steps"])
    executions = args.executions or (like and like["limits"]["worker_attempts"])
    wall = args.wall_seconds or (like and like["limits"]["wall_seconds"])
    samples = args.samples or (like and like["samples"])
    competitions = list(dict.fromkeys(args.competitions or (like and like["competitions"]) or COMPETITIONS))
    if not all((steps, executions, wall, samples)):
        raise ValueError("Give --steps, --executions, --wall-seconds and --samples, or --like <plan>")
    head, clean = scripts_commit(scripts)
    if not clean and not args.allow_dirty_scripts:
        raise ValueError("Benchmark scripts are not committed unchanged at HEAD; commit them first")
    source = extract_commit(args.repo, args.commit, root)
    runtime = load_runtime(source)
    preflight_limits(runtime, steps, executions, wall)
    plan = {"name": args.name, "commit": args.commit,
            "source_manifest_sha256": _file_sha256(source.parent / "manifest.json"),
            "limits": {"model_steps": steps, "worker_attempts": executions, "wall_seconds": wall},
            "competitions": competitions, "samples": samples,
            "order": plan_order(args.name, competitions, samples),
            "binary_sha256": binary_sha(runtime), "scripts_sha256": script_digests(scripts),
            "scripts_commit": head, "scripts_clean": clean,
            "inputs": {c: input_digests(root, c) for c in competitions}, "created_at": time.time()}
    lib.assert_frozen(source)
    changed = {}
    if like:
        # --new-scripts <files>: only the named benchmark scripts may differ (e.g. R38 P3.6);
        # every other digest must match. The change is listed in differences_from_like.
        named = set(args.new_scripts or ())
        old_scripts = like.get("scripts_sha256") or {}
        scripts_ok = set(plan["scripts_sha256"]) | set(old_scripts) <= set(SCRIPT_NAMES) and all(
            plan["scripts_sha256"].get(f) == old_scripts.get(f) for f in SCRIPT_NAMES if f not in named)
        allowed = LIKE_ALLOWED + (("scripts_sha256",) if named and scripts_ok else ())
        fixed = [key for key in LIKE_FIXED if plan[key] != like.get(key) and key not in allowed]
        if fixed:
            raise ValueError(f"Plan differs from {args.like} in: " + ", ".join(fixed))
        changed = {key: [like.get(key), plan[key]] for key in allowed if plan[key] != like.get(key)}
        plan["like"] = args.like
    rc, storage = frozen_context()
    lib.assert_frozen(source)
    if ctx.applies(rc):
        # The one authorized /v1/models GET of this plan, written by the frozen route_context.
        plan["model_context"] = ctx.probe(rc, storage, contexts)
    path.parent.mkdir(exist_ok=True)
    with path.open("x", encoding="utf-8") as handle:
        json.dump(plan, handle, indent=2)
    print(json.dumps({"plan": args.name, "commit": args.commit, "runs": len(plan["order"]),
                      "limits": plan["limits"], "scripts_clean": clean,
                      "model_context_pins": (plan.get("model_context") or {}).get("pins"),
                      **({"differences_from_like": changed} if like else {})}))


def _finished(root, name):
    return (root / "runs" / name / "result.json").is_file() or (root / "runs" / name / "b3.json").is_file()


def _attempts(root, base):
    """Existing intents of a planned entry and its retries, in retry order."""
    intents = root / "b5-intents"
    found = [base] if (intents / (base + ".json")).is_file() else []
    k = 1
    while (intents / f"{base}-r{k}.json").is_file():
        found.append(f"{base}-r{k}")
        k += 1
    return found


def next_run(args):
    """Print the next planned command, and replacement hints for unresolved planned runs."""
    root = args.root.expanduser().resolve()
    plan = load_plan(root, args.plan)
    pending = None
    for entry in plan["order"]:
        attempts = _attempts(root, entry["name"])
        if attempts and not _finished(root, attempts[-1]):
            k = len(attempts)
            print(f"unresolved {attempts[-1]}: reconcile it, then run {entry['name']}-r{k} with "
                  f"--replaces {attempts[-1]} --reason <text>", file=sys.stderr)
        if not attempts and pending is None:
            pending = entry
    if pending is None:
        print("complete")
        return
    print(f"commit {pending['competition']} {pending['name']} --plan {plan['name']} --sample {pending['sample']}"
          + (" --minimal" if pending["variant"] == "minimal" else ""))


def check_plan(plan, args, info, runtime, root):
    base = re.sub(r"-r\d+$", "", args.name)
    entry = {"name": base, "competition": args.competition, "variant": info["variant"], "sample": args.sample}
    if entry not in plan["order"]:
        raise ValueError("Run is not in the frozen plan order")
    for key, label in (("source_manifest_sha256", "source"), ("scripts_sha256", "scripts")):
        if info[key] != plan[key]:
            raise ValueError(f"Benchmark {label} differs from the frozen plan")
    if info["inputs_sha256"] != plan["inputs"].get(args.competition):
        raise ValueError("Prepared inputs differ from the frozen plan")
    if binary_sha(runtime) != plan["binary_sha256"]:
        raise ValueError("Egin binary differs from the frozen plan")
    earlier = [e["name"] for e in plan["order"][:plan["order"].index(entry)] if not _attempts(root, e["name"])]
    if earlier and not args.out_of_order:
        raise ValueError("An earlier plan entry has not started: " + earlier[0] + "; use --out-of-order to override")
    return base


def check_replacement(root, args, base):
    """A planned retry may replace only a crashed attempt that no live process holds."""
    if not args.reason:
        raise ValueError("Give --reason with --replaces")
    attempts = _attempts(root, base)
    old = args.replaces
    if old not in attempts:
        raise ValueError("Replaced run is not an attempt of this plan entry")
    if (root / "b5-intents/reconciled" / (old + ".json")).exists():
        raise ValueError("Run was already replaced: " + old)
    if old != attempts[-1] or args.name != f"{base}-r{len(attempts)}":
        raise ValueError(f"Replace the latest attempt {attempts[-1]} with {base}-r{len(attempts)}")
    if _finished(root, old):
        raise ValueError("Run has a result; it cannot be replaced: " + old)
    if lib.lock_held(root / "locks" / (old + ".lock")):
        raise ValueError("Run lock is still held by a live process: " + old)


# Runs ---------------------------------------------------------------------------------------

def receipt(info, result):
    return {**info, "score": result.get("report"), "status": result["status"],
            "model_stats": result["model_stats"], "model_status": result.get("model_status"),
            "wall_seconds": result.get("wall_seconds"),
            "binary_sha256": (result.get("config") or {}).get("binary_sha256"),
            "evaluator_execution": result.get("evaluator_execution")}


def _key(record):
    return (record.get("plan"), record.get("competition"), record.get("label"), record.get("sample"))


def _select_source(args, root, plan):
    if args.arm == "r5":
        archive = root / "R5.zip"
        if not archive.is_file() or _file_sha256(archive) != R5_ARCHIVE_SHA256:
            raise RuntimeError("Frozen R5 archive or extracted source missing")
        with ZipFile(archive) as frozen:
            for name in frozen.namelist():
                if name.startswith("src/amazonia/") and not name.endswith("/"):
                    extracted = root / "R5" / name
                    if not extracted.is_file() or extracted.read_bytes() != frozen.read(name):
                        raise RuntimeError("Extracted R5 source changed: " + name)
        return None, root / "R5/src"
    commit = R12 if args.arm in ("r12", "minimal") else args.commit or (plan or {}).get("commit")
    if not commit or (plan and commit != plan["commit"]):
        raise ValueError("Give --commit, or a --plan frozen for the same commit")
    return commit, extract_commit(args.repo, commit, root)


def first_message_digest(first):
    """Digest of the first message with Egin's per-step temp workspace name normalized."""
    if first is None:
        return None
    return _sha256(re.sub(r"amazonia-egin-[A-Za-z0-9_]+", "amazonia-egin-*", first).encode("utf-8"))


def run_arm(args, scripts=SCRIPTS, environment=preflight_environment):
    root = args.root.expanduser().resolve()
    plan = load_plan(root, args.plan) if getattr(args, "plan", None) else None
    limits = resolve_limits(args, plan)
    check_sample(args.name, args.sample)
    if not NAME.fullmatch(args.name):
        raise ValueError("Run name must be a plain identifier")
    if getattr(args, "replaces", None) and not plan:
        raise ValueError("--replaces is only for planned runs")
    intents = root / "b5-intents"
    intent = intents / (args.name + ".json")
    if (root / "runs" / args.name).exists() or intent.exists():
        raise ValueError("Run name already exists; use a fresh name")
    minimal = args.arm == "minimal" or getattr(args, "minimal", False)
    commit, source = _select_source(args, root, plan)
    runtime = load_runtime(source)
    preflight_limits(runtime, limits["model_steps"], limits["worker_attempts"], limits["wall_seconds"])
    rc, storage = frozen_context()
    # Planned runs at a source with per-route ceilings must carry the plan's model_contexts
    # record. Both arms get it: the minimal arm is the same non-Home EginSession on the same
    # route with another instructions.md, so it pins the same ceiling and output cap.
    context = (plan or {}).get("model_context")
    if plan and ctx.applies(rc) and not context:
        raise ValueError("Plan has no model_contexts record; freeze a new plan at this source")
    if not plan and ctx.applies(rc):
        print("warning: unplanned run at a source with per-route ceilings gets no model_contexts record; "
              "its checkpoint pins 32,768 tokens, not 131,072", file=sys.stderr)
    variant = "minimal" if minimal else "full"
    label = f"{variant}@{commit[:12]}" if args.arm == "commit" else args.arm
    if args.arm == "commit":
        baseline = ("minimal-instructions-" + commit) if minimal else commit
    else:
        baseline = R5 if args.arm == "r5" else R12 if args.arm == "r12" else "minimal-instructions-r12"
    packaged = Path(runtime.AGENT)
    if not packaged.resolve().is_relative_to(source.resolve()):
        raise RuntimeError("Packaged agent definition is outside the frozen source")
    if minimal:
        runtime.AGENT = minimal_agent(root / ("minimal-agent-" + commit[:12]), packaged)
        identity = MINIMAL_INSTRUCTIONS.decode("utf-8").strip()
    else:
        identity = (packaged / "instructions.md").read_text(encoding="utf-8").strip()
    runner = scripts / ("benchmark_b2.py" if args.competition == "spaceship-titanic"
                        else "benchmark_b2_pilot.py")
    module = runpy.run_path(str(runner))
    lib.assert_frozen(source)
    live = configure(module, args.competition, baseline=baseline, steps=limits["model_steps"],
                     executions=limits["worker_attempts"], wall_seconds=limits["wall_seconds"])
    checked = guard_sessions(live, identity, before=context and (
        lambda store, selection: ctx.check_new_session(rc, storage, context, store=store, selection=selection)))
    info = {"arm": args.arm, "variant": variant, "label": label, "competition": args.competition,
            "sample": args.sample, "plan": plan["name"] if plan else None, "commit": commit,
            "baseline": baseline, "runtime_file": str(runtime.__file__), "limits": limits,
            "agent_instructions_sha256": _file_sha256(Path(runtime.AGENT) / "instructions.md"),
            "task_instructions_sha256": _sha256(live["task_instructions"]().encode("utf-8")),
            "scripts_sha256": script_digests(scripts),
            "source_manifest_sha256": _file_sha256(source.parent / "manifest.json") if commit else None,
            "inputs_sha256": input_digests(root, args.competition),
            "replaces": getattr(args, "replaces", None), "out_of_order": bool(getattr(args, "out_of_order", False)),
            "model_context_pins": context["pins"] if context else None}
    if plan:
        base = check_plan(plan, args, info, runtime, root)
        if args.replaces:
            check_replacement(root, args, base)
        elif args.name != base:
            raise ValueError("A retry name needs --replaces <crashed attempt>")
    replaced = {p.stem for p in (intents / "reconciled").glob("*.json")}
    if args.sample is not None and intents.is_dir():
        for other in intents.glob("*.json"):
            if other.stem not in replaced and other.stem != info["replaces"] and \
                    _key(json.loads(other.read_text(encoding="utf-8"))) == _key(info):
                raise ValueError("Duplicate sample for this plan, competition and arm: " + other.stem)
    environment(live, runtime, args.docker)
    if context:  # refuse before the intent and before any model call
        ctx.check_new_session(rc, storage, context, folder=root)
    started = time.time()
    if info["replaces"]:
        (intents / "reconciled").mkdir(parents=True, exist_ok=True)
        with (intents / "reconciled" / (info["replaces"] + ".json")).open("x", encoding="utf-8") as handle:
            json.dump({"replaced": info["replaces"], "replacement": args.name, "reason": args.reason,
                       "time": started}, handle, indent=2)
    intents.mkdir(exist_ok=True)
    with intent.open("x", encoding="utf-8") as handle:
        json.dump({**info, "started_at": started}, handle, indent=2)
    if args.competition == "spaceship-titanic":
        result = module["pilot"](root, args.name, args.docker)
    else:
        result = module["pilot"](root, args.competition, args.name, args.docker)
    run = root / "runs" / args.name
    state = _read(run / "state/egin_sessions/pilot.json") or {}
    messages = state.get("messages") or [{}]
    first = messages[0].get("content") if isinstance(messages[0], dict) else None
    first = first if isinstance(first, str) else None
    record = {**receipt(info, result), "started_at": started, "finished_at": time.time(),
              "session_identity_checked": bool(checked),
              "session_instructions_sha256": checked[0] if checked else None,
              "first_message_sha256": first_message_digest(first),
              "first_message_matches_identity": (first.replace("\r\n", "\n").startswith(identity)
                                                 if first is not None else None),
              "checkpoint_pins": ctx.checkpoint_pins(state),
              "context_pins_ok": ctx.checkpoint_pins(state) == context["pins"] if context else None}
    (run / "b3.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
    if not checked or record["first_message_matches_identity"] is False:
        raise RuntimeError("Egin session identity was not verified for this arm; see b3.json")
    if context:
        ctx.check_checkpoint(state, context)
    print(json.dumps({"label": label, "competition": args.competition, "sample": args.sample,
                      "report": result.get("report"), "run": args.name,
                      "model_calls": result["model_stats"].get("model_calls")}))


# Command line -------------------------------------------------------------------------------

def _positive(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return number


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    arms = parser.add_subparsers(dest="arm", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("competition", choices=COMPETITIONS)
    common.add_argument("name", help="fresh run name; never reused")
    common.add_argument("--root", type=Path, default=ROOT)
    common.add_argument("--repo", type=Path, default=REPO, help="checkout holding the source commits")
    common.add_argument("--docker", type=Path, default=DOCKER)
    common.add_argument("--steps", type=_positive, help=f"Egin model steps (default {STEPS})")
    common.add_argument("--executions", type=_positive, help=f"run_solution cap (default {EXECUTIONS})")
    common.add_argument("--wall-seconds", type=_positive, help=f"model turn deadline (default {WALL_SECONDS})")
    for arm in ("r5", "r12", "minimal"):
        arms.add_parser(arm, parents=[common]).add_argument("--sample", type=_positive)
    commit = arms.add_parser("commit", parents=[common],
                             help="src/amazonia extracted from a commit of this checkout")
    commit.add_argument("--sample", type=_positive, required=True, help="the name must end with -s<N>[-r<k>]")
    commit.add_argument("--commit", help="full 40-character SHA (optional with --plan)")
    commit.add_argument("--plan", help="frozen plan name; refuses any mismatch")
    commit.add_argument("--minimal", action="store_true",
                        help="replace only instructions.md with the one-line identity")
    commit.add_argument("--replaces", help="crashed planned attempt this retry replaces")
    commit.add_argument("--reason", help="why the replaced attempt is abandoned")
    commit.add_argument("--out-of-order", action="store_true", help="start before earlier plan entries")
    plan = arms.add_parser("freeze", help="write an immutable B5 plan under <root>/b5-plans")
    plan.add_argument("name")
    plan.add_argument("--commit", required=True)
    plan.add_argument("--like", help="copy limits, tasks and samples; refuse other differences")
    plan.add_argument("--steps", type=_positive)
    plan.add_argument("--executions", type=_positive)
    plan.add_argument("--wall-seconds", type=_positive)
    plan.add_argument("--samples", type=_positive)
    plan.add_argument("--competitions", nargs="+", choices=COMPETITIONS)
    plan.add_argument("--allow-dirty-scripts", action="store_true")
    plan.add_argument("--new-scripts", nargs="+", choices=SCRIPT_NAMES, metavar="SCRIPT",
                      help="with --like: these benchmark scripts may differ (listed as a difference)")
    plan.add_argument("--root", type=Path, default=ROOT)
    plan.add_argument("--repo", type=Path, default=REPO)
    upcoming = arms.add_parser("next", help="print the next planned command")
    upcoming.add_argument("plan")
    upcoming.add_argument("--root", type=Path, default=ROOT)
    summary = arms.add_parser("summarize", help="read-only table of saved runs by plan, competition and arm")
    summary.add_argument("prefix")
    summary.add_argument("--root", type=Path, default=ROOT)
    summary.add_argument("--json", action="store_true")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.arm == "summarize":
        groups = summarize(args.root.expanduser().resolve(), args.prefix)
        print(json.dumps(groups, indent=2) if args.json else render(groups))
    elif args.arm == "freeze":
        freeze(args)
    elif args.arm == "next":
        next_run(args)
    else:
        run_arm(args)


if __name__ == "__main__":
    main()
