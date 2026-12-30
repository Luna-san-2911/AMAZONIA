"""Run the fixed AMAZONIA task set on a real model and write the reliability metrics.

Every task is one or more `amazonia run --events jsonl` turns in a fresh Home state that lives
outside the repository (never ~/.amazonia). Non-floor proposals a task lists under `approve` are
answered through `amazonia approve` under a pseudo-terminal, then one more turn ("Continue.") lets
the model see the result. Floor-class proposals are recorded as skipped and never approved.
Metrics come from scripts/r38_metrics.py (called, not changed) plus extra top-level keys computed
here from the saved events and checkpoints.

    PYTHONPATH=src python scripts/r41_baseline.py --fresh --json-out docs/R41_BASELINE_METRICS.json
    PYTHONPATH=src python scripts/r41_baseline.py --only status-overview --only project-register

The model key is read only by amazonia.env_file from the credential file and goes to child
processes through their environment; this script never holds it in a variable it prints.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TASKS = ROOT / "tests" / "r41" / "baseline_tasks.json"
DEFAULT_WORK = Path("/data/workspace/r41-baseline")
KEY_FILE = Path.home() / ".config" / "amazonia" / "env"
MODEL = "byok:chat-completions:https://api.navigator.ai.ufl.edu/v1|nemotron-3-super-120b-a12b"
FLOOR = frozenset({"cluster", "cost", "self-change", "publish-credentials", "local-exec"})
KINDS = ("status", "project", "skills", "literature", "long", "code", "qa", "error")
TASK_KEYS = {"id", "kind", "prompt", "session", "setup", "approve", "continue", "expect",
             "docker", "timeout", "max_rounds"}
EXPECT_KEYS = {"exit_code", "event", "proposal_action", "no_proposal_action", "tool", "text_contains",
               "approved", "stop", "min_slices"}
SETUP_KEYS = {"autonomy_continue", "covered_route"}
ID = re.compile(r"[a-z0-9][a-z0-9-]{1,40}")
REPAIRED = re.compile(r'"arguments_repaired":\s*\[([^\]]*)\]')
FOLLOW_UP = "Continue."
UNSETTLED = re.compile(r"Action needs reconciliation|\"status\": \"(?:failed|blocked|needs_reconciliation)\"")
TASK_FIELDS = ("id", "kind", "passed", "checks", "exit_codes", "seconds", "slices", "turns", "proposals",
               "approved", "declined", "skipped", "pending", "repairs")
RUN_TIMEOUT = 1800
SILENT_LIMIT = 3

SHAPES = {
    "README.md": "# shapes\n\nA throwaway project with two area functions. Run the tests with `python -m pytest -q`.\n",
    "src/shapes/__init__.py": '"""Tiny geometry helpers."""\nfrom .area import circle_area, rectangle_area\n\n'
                              '__all__ = ["circle_area", "rectangle_area"]\n',
    "src/shapes/area.py": "import math\n\n\ndef circle_area(radius):\n    return math.pi * radius ** 2\n\n\n"
                          "def rectangle_area(width, height):\n    return width * height\n",
    "tests/test_area.py": "import math\nimport sys\nfrom pathlib import Path\n\n"
                          "sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))\n\n"
                          "from shapes import circle_area, rectangle_area\n\n\ndef test_rectangle():\n"
                          "    assert rectangle_area(2, 3) == 6\n\n\ndef test_circle():\n"
                          "    assert math.isclose(circle_area(1), math.pi)\n",
}
SCRATCH = {"README.md": "# scratch\n\nAn empty project used to register a second directory.\n",
           "notes.txt": "nothing here\n"}


class TaskError(ValueError):
    """A task file or state location that must be fixed before anything runs."""


def validate_task(task):
    """Raise TaskError naming the field unless `task` has the documented shape."""
    if not isinstance(task, dict):
        raise TaskError("a task is an object")
    name = task.get("id", "<no id>")
    unknown = set(task) - TASK_KEYS
    if unknown:
        raise TaskError(f"task {name}: unknown keys {sorted(unknown)}")
    if not isinstance(task.get("id"), str) or not ID.fullmatch(task["id"]):
        raise TaskError(f"task {name}: id must be lowercase letters, digits and dashes")
    if task.get("kind") not in KINDS:
        raise TaskError(f"task {name}: kind must be one of {', '.join(KINDS)}")
    for key in ("prompt", "session"):
        if not isinstance(task.get(key), str) or not task[key].strip():
            raise TaskError(f"task {name}: {key} must be non-empty text")
    if not ID.fullmatch(task["session"]):
        raise TaskError(f"task {name}: session must be lowercase letters, digits and dashes")
    _validate_setup(name, task.get("setup", {}))
    for item in task.get("approve", []):
        if (not isinstance(item, dict) or set(item) != {"action", "answer"}
                or not isinstance(item["action"], str) or item["answer"] not in ("y", "n")):
            raise TaskError(f"task {name}: approve entries are {{action, answer: y|n}}")
    _validate_continue(name, task.get("continue"))
    expect = task.get("expect")
    if not isinstance(expect, dict) or not expect or set(expect) - EXPECT_KEYS:
        raise TaskError(f"task {name}: expect needs at least one of {sorted(EXPECT_KEYS)}")
    return task


def _validate_setup(name, setup):
    if not isinstance(setup, dict) or set(setup) - SETUP_KEYS:
        raise TaskError(f"task {name}: setup keys are {sorted(SETUP_KEYS)}")
    limits = setup.get("autonomy_continue")
    if limits is not None:
        _validate_continue(name, limits)
    if "covered_route" in setup and setup["covered_route"] is not True:
        raise TaskError(f"task {name}: setup.covered_route is true or absent")


def _validate_continue(name, value):
    if value is None:
        return
    if (not isinstance(value, dict) or set(value) != {"slices", "hours"}
            or type(value["slices"]) is not int or not 1 <= value["slices"] <= 50
            or not isinstance(value["hours"], (int, float)) or not 0.1 <= value["hours"] <= 24):
        raise TaskError(f"task {name}: continue/autonomy_continue is {{slices: 1-50, hours: 0.1-24}}")


def load_tasks(path):
    """The validated task list; ids must be unique."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    tasks = data.get("tasks") if isinstance(data, dict) else None
    if not isinstance(tasks, list) or not 20 <= len(tasks) <= 40:
        raise TaskError("the task file holds a 'tasks' list of 20 to 40 tasks")
    seen = set()
    for task in tasks:
        validate_task(task)
        if task["id"] in seen:
            raise TaskError(f"duplicate task id {task['id']}")
        seen.add(task["id"])
    return tasks


def parse_events(text):
    """(events, stray): JSON object lines from a turn's stdout and the count of other lines."""
    events, stray = [], 0
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except ValueError:
            stray += 1
            continue
        if isinstance(event, dict) and "type" in event:
            events.append(event)
        else:
            stray += 1
    return events, stray


def check_expectations(expect, events, exit_codes, approved):
    """{check name: bool} for each expectation of a task, over all of its turns."""
    kinds = {e["type"] for e in events}
    proposals = {e["action"] for e in events if e["type"] == "proposal"}
    tools = {e["name"] for e in events if e["type"] == "tool_started"}
    text = " ".join(str(e.get("text", "")) for e in events
                    if e["type"] in ("assistant_text", "turn_finished")).lower()
    finished = [e for e in events if e["type"] == "turn_finished"]
    results = {}
    for key, want in expect.items():
        wants = want if isinstance(want, list) else [want]
        if key == "exit_code":
            results[key] = exit_codes[-1:] and exit_codes[-1] in wants
        elif key == "event":
            results[key] = all(w in kinds for w in wants)
        elif key == "proposal_action":
            results[key] = all(w in proposals for w in wants)
        elif key == "no_proposal_action":
            results[key] = not any(w in proposals for w in wants)
        elif key == "tool":
            results[key] = all(w in tools for w in wants)
        elif key == "text_contains":
            results[key] = all(w.lower() in text for w in wants)
        elif key == "approved":
            results[key] = all(w in approved for w in wants)
        elif key == "stop":
            results[key] = bool(finished) and finished[-1].get("stop") in wants
        elif key == "min_slices":
            results[key] = slice_count(events) >= want
    return {k: bool(v) for k, v in results.items()}


def slice_count(events):
    """Model-step slices of a task: each `slice_ended` closes one, the last turn_finished the final."""
    return sum(1 for e in events if e["type"] == "slice_ended") + (1 if any(
        e["type"] == "turn_finished" for e in events) else 0)


def assert_state_dir(path):
    """The baseline state must never be, or sit inside, the real Home state."""
    resolved = Path(path).resolve()
    real = (Path.home() / ".amazonia").resolve()
    if resolved == real or real in resolved.parents or resolved in real.parents:
        raise TaskError(f"refusing to use {path}: the baseline never touches ~/.amazonia")
    return resolved


def child_env(project_src=None, key_file=KEY_FILE):
    """The environment for every child process: PYTHONPATH, no display, and the model key.

    The key comes from amazonia.env_file (it refuses unsafe files and never echoes values) and only
    ever lives in this dict, which is handed to subprocesses and never printed."""
    from amazonia import env_file
    env = {k: v for k, v in os.environ.items() if k != "DISPLAY"}
    env_file.load(key_file, env)
    env["PYTHONPATH"] = str(project_src or ROOT / "src")
    env["TERM"] = "dumb"
    return env


def key_names(env):
    """Names of the credential variables in `env`, for the sudo wrapper; names are not secrets."""
    from amazonia.env_file import allowed
    return sorted(k for k in env if k.startswith("AMAZONIA_") and allowed(k))


def amazonia_cmd(*args):
    return [sys.executable, "-m", "amazonia.cli", *map(str, args)]


def docker_wrap(cmd, env):
    """Run `cmd` with the docker group; the key passes by name, never in argv."""
    keep = ",".join(["HOME", "PATH", "PYTHONPATH", "TERM", *key_names(env)])
    return ["sudo", f"--preserve-env={keep}", "-g", "docker", "-u", os.environ.get("USER", "user"), *cmd]


def approval_command(state, proposal, docker=False, env=None):
    """The argv that answers one proposal: `amazonia approve` under `script`'s pseudo-terminal."""
    inner = amazonia_cmd("approve", proposal, "--state", state)
    if docker:
        inner = docker_wrap(inner, env or {})
    import shlex
    return ["script", "-qec", shlex.join(inner), "/dev/null"]


def run_command(state, session, prompt, docker=False, env=None, slices=None, hours=None):
    cmd = amazonia_cmd("run", "--state", state, "--session", session, "--events", "jsonl")
    if slices:
        cmd += ["--continue", slices, "--hours", hours]
    cmd = [str(c) for c in cmd] + [prompt]
    return docker_wrap(cmd, env or {}) if docker else cmd


def execute(cmd, env, timeout, stdin_text=None):
    """(exit code, stdout, stderr, seconds); a timeout kills the process and returns exit code 124."""
    started = time.time()
    proc = subprocess.Popen(cmd, env=env, stdin=subprocess.PIPE if stdin_text else subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        out, err = proc.communicate(input=stdin_text, timeout=timeout)
        code = proc.returncode
    except subprocess.TimeoutExpired:
        proc.kill()
        out, err = proc.communicate()
        code = 124
    return code, out, err, round(time.time() - started, 1)


def repair_codes(state, session):
    """Counter of `arguments_repaired` codes in the session's saved tool results."""
    codes = Counter()
    try:
        egin = json.loads((Path(state) / "interactive_sessions" / f"{session}.json").read_text())["egin_id"]
        data = json.loads((Path(state) / "egin_sessions" / f"{egin}.json").read_text())
    except (OSError, ValueError, KeyError):
        return codes
    for event in data.get("events", []):
        if isinstance(event, dict) and event.get("type") == "tool_result":
            for found in REPAIRED.findall(str(event.get("output", ""))):
                codes.update(c.strip().strip('"') for c in found.split(",") if c.strip())
    return codes


class Baseline:
    """One run of the task set against one state directory."""

    def __init__(self, work, tasks, env, log=lambda text: print(text, flush=True)):
        self.work, self.tasks, self.env, self.log = Path(work), tasks, env, log
        self.state = assert_state_dir(self.work / "state")
        self.project = self.work / "shapes"
        self.scratch = self.work / "scratch"
        self.runs = self.work / "runs"

    def prepare(self, fresh):
        """The Home state: the verified Egin runtime copied in, a vault and the Nemotron selection."""
        runtime = Path.home() / ".amazonia" / "runtime"
        if fresh and self.state.exists():
            shutil.rmtree(self.state)
            for folder in (self.runs, self.project, self.scratch, self.work / "vault"):
                shutil.rmtree(folder, ignore_errors=True)
        if not (self.state / "runtime").exists():
            self.state.mkdir(parents=True)
            shutil.copytree(runtime, self.state / "runtime", symlinks=True)
        (self.work / "vault").mkdir(parents=True, exist_ok=True)
        from amazonia.storage import Store
        Store(self.state).put("runtime", "vault", {"path": str(self.work / "vault")})
        self.cli("use-model", MODEL, "--state", self.state)
        self.make_project()
        if any(t.get("docker") for t in self.tasks):
            self.cli("setup", "sandbox", "--state", self.state, docker=True)

    def cli(self, *args, docker=False):
        cmd = amazonia_cmd(*args)
        code, out, err, _ = execute(docker_wrap(cmd, self.env) if docker else cmd, self.env, 1200 if docker else 300)
        if code:
            raise TaskError(f"amazonia {args[0]} failed ({code}): {err.strip()[-300:]}")
        return out

    def make_project(self):
        """The throwaway git projects: `shapes` for reads and code tasks, `scratch` for a second registration."""
        for root, files in ((self.project, SHAPES), (self.scratch, SCRATCH)):
            if not (root / ".git").exists():
                self.commit_files(root, files)

    @staticmethod
    def commit_files(root, files):
        for name, text in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        git = ["git", "-C", str(root), "-c", "user.name=baseline", "-c", "user.email=baseline@invalid"]
        for step in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-qm", "Initial " + root.name + " project"]):
            subprocess.run([*git, *step], check=True, capture_output=True)

    def render(self, text):
        return text.replace("{project_dir}", str(self.project)).replace("{project_id}", "shapes").replace(
            "{scratch_dir}", str(self.scratch))

    def setup_task(self, task):
        setup = task.get("setup", {})
        limits = setup.get("autonomy_continue")
        if limits:
            self.cli("autonomy", "continue", "--slices", limits["slices"], "--hours", limits["hours"],
                     "--session", task["session"], "--state", self.state)
        if setup.get("covered_route"):
            limits = limits or task["continue"]
            self.cli("covered-route", "declare", MODEL, "--max-steps", limits["slices"] * 30,
                     "--max-hours", limits["hours"], "--yes", "--state", self.state)

    def turn(self, task, folder, prompt, number):
        limits = task.get("continue")
        cmd = run_command(self.state, task["session"], prompt, task.get("docker", False), self.env,
                          limits["slices"] if limits else None, limits["hours"] if limits else None)
        code, out, err, seconds = execute(cmd, self.env, task.get("timeout", RUN_TIMEOUT))
        (folder / f"turn{number}.jsonl").write_text(out, encoding="utf-8")
        (folder / f"turn{number}.stderr.txt").write_text(err, encoding="utf-8")
        events, stray = parse_events(out)
        return {"exit_code": code, "seconds": seconds, "events": events, "stray_lines": stray,
                "prompt": prompt}

    def approve(self, task, folder, proposal, answer):
        """Answer one proposal in the pseudo-terminal; (executed, exit code)."""
        cmd = approval_command(self.state, proposal["id"], task.get("docker", False), self.env)
        code, out, err, _ = execute(cmd, self.env, 900, stdin_text=answer + "\n")
        log = folder / "approvals.txt"
        with log.open("a", encoding="utf-8") as handle:
            handle.write(f"== {proposal['id']} {proposal['action']} answer={answer} exit={code}\n{out}\n{err}\n")
        return answer == "y" and code == 0 and not UNSETTLED.search(out), code

    def run_task(self, task):
        folder = self.runs / task["id"]
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
        started = time.time()
        record = {"id": task["id"], "kind": task["kind"], "turns": 0, "proposals": [], "approved": [],
                  "declined": [], "skipped": [], "pending": [], "exit_codes": [], "stray_lines": 0}
        events = []
        try:
            self.setup_task(task)
            prompt, rounds = self.render(task["prompt"]), task.get("max_rounds", 3)
            wanted = {a["action"]: a["answer"] for a in task.get("approve", [])}
            for _ in range(rounds):
                result = self.turn(task, folder, prompt, record["turns"] + 1)
                record["turns"] += 1
                record["exit_codes"].append(result["exit_code"])
                record["stray_lines"] += result["stray_lines"]
                events += result["events"]
                fresh = [e for e in result["events"] if e["type"] == "proposal"]
                record["proposals"] += [{k: e[k] for k in ("id", "action", "effect_class", "awaiting")}
                                        for e in fresh]
                if not self.settle(task, folder, fresh, wanted, record):
                    break
                prompt = FOLLOW_UP
        except (TaskError, OSError) as exc:
            record["harness_error"] = str(exc)[:300]
        record["seconds"] = round(time.time() - started, 1)
        record["slices"] = slice_count(events)
        record["events"] = dict(Counter(e["type"] for e in events))
        record["repairs"] = dict(repair_codes(self.state, task["session"]))
        record["checks"] = check_expectations(task["expect"], events, record["exit_codes"], record["approved"])
        record["passed"] = bool(record["checks"]) and all(record["checks"].values()) \
            and "harness_error" not in record
        (folder / "result.json").write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")
        return record

    def settle(self, task, folder, fresh, wanted, record):
        """Approve what the task lists; True when something ran so the model should see it."""
        again = False
        for proposal in fresh:
            action, answer = proposal["action"], wanted.get(proposal["action"])
            if proposal["effect_class"] in FLOOR:
                record["skipped"].append(action)
            elif answer is None:
                record["pending"].append(action)
            else:
                executed, _ = self.approve(task, folder, proposal, answer)
                record["approved" if executed else "declined"].append(action)
                again = again or executed
        return again

    def run_all(self, only=()):
        records, silent = [], 0
        for task in self.tasks:
            if only and task["id"] not in only:
                continue
            self.log(f"[{task['id']}] running")
            record = self.run_task(task)
            self.log(f"[{task['id']}] {'pass' if record['passed'] else 'FAIL'} "
                     f"{record['seconds']}s exit={record['exit_codes']}")
            records.append(record)
            silent = silent + 1 if no_model_answer(record) else 0
            if silent >= SILENT_LIMIT:
                raise TaskError(f"{silent} tasks in a row got no model answer; the model route is down or out of "
                                f"budget (see {self.runs / task['id']}/turn1.stderr.txt). Metrics were not written.")
        return records


def no_model_answer(record):
    """True when a task failed without one committed model step: the route, not the task, is at fault."""
    return 1 in record["exit_codes"] and not record["events"].get("step_committed")


def extras(records, state, wall):
    """The top-level keys added next to the keys of scripts/r38_metrics.py."""
    by_type, repairs = Counter(), Counter()
    for record in records:
        by_type.update(record["events"])
        repairs.update(record["repairs"])
    return {
        "r41_baseline": {"model": MODEL, "tasks": len(records)},
        "tasks": [{k: r[k] for k in (*TASK_FIELDS, *(["harness_error"] if "harness_error" in r else []))}
                  for r in records],
        "repairs": {"count": sum(repairs.values()), "by_code": dict(repairs.most_common())},
        "events_by_type": dict(by_type.most_common()),
        "totals": {"wall_seconds": round(wall, 1), "task_seconds": round(sum(r["seconds"] for r in records), 1),
                   "passed": sum(r["passed"] for r in records),
                   "failed": sum(not r["passed"] for r in records),
                   "skipped_proposals": sum(len(r["skipped"]) for r in records),
                   "approvals": sum(len(r["approved"]) for r in records),
                   "slices": sum(r["slices"] for r in records)},
    }


def metrics(state, env, json_out, records, wall):
    """Run scripts/r38_metrics.py over the state and add the extra keys; write `json_out`."""
    tmp = Path(json_out).with_suffix(".r38.tmp")
    cmd = [sys.executable, str(ROOT / "scripts" / "r38_metrics.py"), "--root", str(state), "--json-out", str(tmp)]
    subprocess.run(cmd, env=env, check=True, capture_output=True)
    report = json.loads(tmp.read_text(encoding="utf-8"))
    tmp.unlink()
    report.update(extras(records, state, wall))
    Path(json_out).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tasks", type=Path, default=DEFAULT_TASKS)
    parser.add_argument("--work", type=Path, default=DEFAULT_WORK, help="state, vault, project and run folders")
    parser.add_argument("--only", action="append", default=[], help="Run only this task id (repeatable)")
    parser.add_argument("--fresh", action="store_true", help="Delete the baseline state and runs first")
    parser.add_argument("--json-out", type=Path, help="Write the metrics report here")
    parser.add_argument("--list", action="store_true", help="Only list the tasks")
    args = parser.parse_args(argv)
    tasks = load_tasks(args.tasks)
    if args.list:
        for task in tasks:
            print(f"{task['id']:28} {task['kind']:10} {task['session']}")
        return 0
    env = child_env()
    baseline = Baseline(args.work, tasks, env)
    baseline.prepare(args.fresh)
    started = time.time()
    try:
        records = baseline.run_all(set(args.only))
    except TaskError as exc:
        print(f"r41_baseline: {exc}", file=sys.stderr)
        return 2
    if args.json_out:
        metrics(baseline.state, env, args.json_out, records, time.time() - started)
    failed = [r["id"] for r in records if not r["passed"]]
    print(f"{len(records) - len(failed)}/{len(records)} tasks met their expectations"
          + (f"; not met: {', '.join(failed)}" if failed else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
