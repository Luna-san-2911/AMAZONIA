"""Bounded recovery for explicit missing dependencies in terminal job failures.

Logs are evidence, never commands or package specifications. Only exact
campaign-approved alternative runtimes may be selected automatically.
"""
from __future__ import annotations

import os
import re
import shlex
import time
from pathlib import Path

from .storage import Blocked, contained, write_json

_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.+-]{0,127}")
_MODULE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.+-]*(?:/[A-Za-z0-9][A-Za-z0-9_.+-]*)+")
_PATTERNS = (
    re.compile(r"(?:^|:\s+)([A-Za-z0-9][A-Za-z0-9_.+-]*): command not found\s*$"),
    re.compile(r"^ModuleNotFoundError: No module named ['\"]([A-Za-z0-9_.]+)['\"]\s*$"),
    re.compile(r"^Error in library\([^)]+\)\s*:\s*there is no package called [‘\x22\x27]([A-Za-z0-9_.]+)[’\x22\x27]\s*$"),
    re.compile(r"^/[^\n]*?: (?:line \d+: )?exec: ([A-Za-z0-9][A-Za-z0-9_.+-]*): not found\s*$"),
    re.compile(r"^/[^\n]*?: line \d+: ([A-Za-z0-9][A-Za-z0-9_.+-]*): No such file or directory\s*$"),
)

def normalize_rules(rules):
    from .software import normalize
    if not isinstance(rules, list) or len(rules) > 8:
        raise ValueError("At most eight approved dependency recovery alternatives")
    result = []
    for rule in rules:
        if not isinstance(rule, dict) or set(rule) not in (
                {"missing", "modules", "tests"}, {"missing", "recipe"}):
            raise ValueError("Recovery requires missing dependency names and modules/tests or a recipe")
        missing = rule["missing"]
        if (not isinstance(missing, list) or not 1 <= len(missing) <= 20 or
                any(not isinstance(x, str) or not _NAME.fullmatch(x) for x in missing)):
            raise ValueError("Invalid exact missing dependency names")
        rec = {"missing": sorted(set(missing))}
        if "modules" in rule:
            modules = rule["modules"]
            tests = rule["tests"]
            if (not isinstance(modules, list) or not 1 <= len(modules) <= 8 or
                    any(not isinstance(x, str) or not _MODULE.fullmatch(x) for x in modules)):
                raise ValueError("Use exact site module name/version strings")
            # Reuse the same bounded smoke-test argv validation as recipes.
            normalize({"backend": "conda", "packages": ["python=3.11"], "tests": tests})
            rec.update(modules=modules, tests=tests)
        else:
            rec["recipe"] = normalize(rule["recipe"])
        if rec in result:
            raise ValueError("Duplicate recovery alternative")
        result.append(rec)
    return result

def missing_dependencies(log: Path) -> set[str]:
    """Bounded terminal log tail; ambiguous or generic errors are not guessed."""
    if log.is_symlink() or not log.is_file():
        return set()
    with log.open("rb") as f:
        f.seek(0, 2)
        f.seek(max(0, f.tell() - 65536))
        tail = f.read(65536).decode("utf-8", errors="replace")
    found = set()
    for line in tail.splitlines():
        for pattern in _PATTERNS:
            match = pattern.search(line)
            if match:
                found.add(match.group(1))
    return found

def choose(rules, log, attempts):
    found = missing_dependencies(log)
    if not found:
        return None
    used = {a.get("dependency_recovery") for a in attempts}
    for i, rule in enumerate(rules):
        # All explicitly diagnosed dependencies must be addressed by a complete
        # replacement runtime. Do not accidentally stack incompatible prefixes.
        if i not in used and found <= set(rule["missing"]):
            return i
    return None

def command_for_rule(store, rule, argv, *, installer=None):
    if "modules" in rule:
        # Quoted, reviewed names and argv; never evaluate log content.
        # Load modules, test them, and run the original command in one shell.
        script = "set -e\nmodule load " + shlex.join(rule["modules"]) + "\n"
        script += "\n".join(shlex.join(t) for t in rule["tests"])
        script += "\nmodule list >&2\nexec " + shlex.join(argv)
        return ["bash", "-lc", script], {"modules": rule["modules"], "tests": rule["tests"]}
    if installer is None:
        from .software import install
        installer = install
    receipt = installer(store, rule["recipe"])
    if receipt.get("status") != "validated":
        raise Blocked("Software recovery has no validated installation receipt")
    return [*receipt["invocation"], *argv], {
        "environment": receipt["id"], "resolved_fingerprint": receipt["resolved_fingerprint"]}

def run_recovery(store, campaign_id, step_id):
    """Run only the persisted, scheduler-bound approved retry on a compute node."""
    from .campaign import load_contract
    from .discovery import compute_only
    from .remote import config_for
    compute_only()
    config = config_for(store)
    c = load_contract(store, campaign_id)
    step = next((s for s in c.steps if s.id == step_id), None)
    if c.host != config["id"] or step is None or step.kind != "command":
        raise Blocked("Invalid dependency recovery step")
    current = os.environ["SLURM_JOB_ID"]
    name = os.environ.get("SLURM_JOB_NAME")
    for _ in range(15):
        state = store.get("states", c.id, {})
        rec = state.get("steps", {}).get(step.id, {})
        attempts = rec.get("attempts", [])
        a = attempts[-1] if attempts else {}
        if (rec.get("status") != "active" or not current.isdigit() or
                name != a.get("name") or a.get("job_id") not in (None, current)):
            raise Blocked("Dependency recovery job identity mismatch")
        if a.get("job_id") == current:
            break
        time.sleep(2)
    else:
        raise Blocked("Dependency recovery submission receipt unconfirmed")
    index = a.get("dependency_recovery")
    if type(index) is not int or not 0 <= index < len(step.software_recovery):
        raise Blocked("No approved dependency recovery alternative")
    expected = contained(Path(c.workspace), Path("steps") / step.id / f"attempt-{a['number']:03d}")
    if Path.cwd().resolve() != expected or Path(a["work"]).resolve() != expected:
        raise Blocked("Dependency recovery workspace mismatch")
    command, evidence = command_for_rule(store, step.software_recovery[index], step.argv)
    write_json(expected / ".amazonia-software-recovery.json", {"alternative": index,
               "contract": c.fingerprint, "job_id": current, **evidence})
    # Replace this process; Slurm sees the original command's exit status.
    os.execvp(command[0], command)
