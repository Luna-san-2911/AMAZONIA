"""Helpers for scripts/benchmark_b3.py: frozen commit source, locks, digests and B5 summaries."""
from contextlib import contextmanager
import hashlib
import importlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import time
from uuid import uuid4


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def file_sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def git(repo, *args, text=True, data=None):
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=text,
                          input=data, check=False)


def _blob_id(data, length):
    algorithm = hashlib.sha1 if length == 40 else hashlib.sha256
    return algorithm(b"blob %d\0" % len(data) + data).hexdigest()


# Frozen source ------------------------------------------------------------------------------

def resolve_commit(repo, sha):
    """Return a full commit SHA, refusing abbreviations, unknown commits and a dirty HEAD."""
    if not re.fullmatch(r"[0-9a-f]{40}", sha or ""):
        raise ValueError("Give the full 40-character lowercase commit SHA")
    found = git(repo, "rev-parse", "--verify", "--quiet", sha + "^{commit}")
    if found.returncode or found.stdout.strip() != sha:
        raise ValueError("Unknown commit in the AMAZONIA checkout")
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    dirty = git(repo, "status", "--porcelain", "--untracked-files=all", "--", "src/amazonia")
    if head == sha and (dirty.returncode or dirty.stdout.strip()):
        raise ValueError("Uncommitted src/amazonia changes at HEAD; commit them or name another SHA")
    return sha


def _tree(repo, sha):
    """Blob IDs of src/amazonia at a commit; no attributes, filters or line-ending conversion."""
    listing = git(repo, "ls-tree", "-r", "-z", "--full-tree", sha, "--", "src/amazonia", text=False)
    if listing.returncode:
        raise ValueError("git ls-tree failed for the commit: "
                         + listing.stderr.decode(errors="replace").strip())
    tree = {}
    for entry in filter(None, listing.stdout.split(b"\0")):
        meta, raw = entry.split(b"\t", 1)
        mode, kind, blob = meta.decode("ascii").split()
        path = raw.decode("utf-8")
        parts = PurePosixPath(path).parts
        if kind != "blob" or mode not in ("100644", "100755") or parts[:2] != ("src", "amazonia") or ".." in parts:
            raise ValueError("Unsupported entry in the source tree: " + path)
        tree[path] = blob
    if "src/amazonia/egin_runtime.py" not in tree:
        raise ValueError("Commit has no AMAZONIA Egin runtime")
    return tree


def _blobs(repo, ids):
    ids = sorted(set(ids))
    out = git(repo, "cat-file", "--batch", text=False, data=("\n".join(ids) + "\n").encode("ascii"))
    if out.returncode:
        raise ValueError("git cat-file failed for the commit")
    data, position, contents = out.stdout, 0, {}
    for blob in ids:
        end = data.index(b"\n", position)
        name, kind, size = data[position:end].decode("ascii").split()
        content = data[end + 1:end + 1 + int(size)]
        if name != blob or kind != "blob" or _blob_id(content, len(blob)) != blob:
            raise ValueError("Git returned an unexpected object for " + blob)
        contents[blob] = content
        position = end + 1 + int(size) + 1
    return contents


def _verify_extracted(folder, sha, tree):
    try:
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        recorded = {path: entry["blob"] for path, entry in manifest["files"].items()}
        ok = manifest["commit"] == sha and recorded == tree
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        ok = False
    if not ok:
        raise RuntimeError("Extracted source manifest does not match the commit tree")
    present = {p.relative_to(folder).as_posix() for p in folder.rglob("*")
               if p.is_file() or p.is_symlink()} - {"manifest.json"}
    if present != set(tree):
        raise RuntimeError("Extracted source has missing or extra files: "
                           + ", ".join(sorted(present ^ set(tree))[:5]))
    for path, blob in tree.items():
        target = folder / path
        content = b"" if target.is_symlink() else target.read_bytes()
        if (target.is_symlink() or _blob_id(content, len(blob)) != blob
                or sha256(content) != manifest["files"][path]["sha256"]):
            raise RuntimeError("Extracted source changed: " + path)


def extract_commit(repo, sha, root):
    """Extract src/amazonia blobs at a commit once and verify them on every use."""
    sha = resolve_commit(repo, sha)
    tree = _tree(repo, sha)
    folder = root / ("src-" + sha[:12])
    if folder.is_symlink():
        raise RuntimeError("Extracted source folder is redirected")
    if not folder.exists():
        contents = _blobs(repo, tree.values())
        staging = root / (".src-" + sha[:12] + "-" + uuid4().hex)
        for path, blob in tree.items():
            (staging / path).parent.mkdir(parents=True, exist_ok=True)
            (staging / path).write_bytes(contents[blob])
        manifest = {"commit": sha, "files": {path: {"blob": blob, "sha256": sha256(contents[blob])}
                                             for path, blob in tree.items()}}
        (staging / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
        try:
            os.replace(staging, folder)
        except OSError:
            # Another launch extracted the same commit first; verify its copy instead.
            shutil.rmtree(staging)
            if not folder.is_dir():
                raise
    _verify_extracted(folder, sha, tree)
    return folder / "src"


def assert_frozen(source):
    for name, module in list(sys.modules.items()):
        if (name == "amazonia" or name.startswith("amazonia.")) and getattr(module, "__file__", None):
            if not Path(module.__file__).resolve().is_relative_to(source.resolve()):
                raise RuntimeError("Module outside the frozen source: " + name)


def load_runtime(source):
    """Import amazonia.egin_runtime from a frozen source tree only."""
    if any(name == "amazonia" or name.startswith("amazonia.") for name in sys.modules):
        raise RuntimeError("amazonia was already imported before selecting the frozen source")
    sys.dont_write_bytecode = True  # keep the verified tree free of extra files
    sys.path.insert(0, str(source))
    runtime = importlib.import_module("amazonia.egin_runtime")
    assert_frozen(source)
    return runtime


# Locks and digests --------------------------------------------------------------------------

@contextmanager
def exclusive(path, wait):
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + wait
    while True:
        try:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            break
        except FileExistsError:
            if time.monotonic() > deadline:
                raise RuntimeError("Lock busy; remove a stale " + path.name + " only if no run is active") from None
            time.sleep(0.2)
    try:
        yield
    finally:
        path.unlink(missing_ok=True)


def lock_held(path):
    """Whether a live process holds the runner's OS lease on this lock file (amazonia local_lock)."""
    if not path.exists():
        return False
    with path.open("r+b", buffering=0) as handle:
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            return True
    return False


def tree_digest(directory):
    files = sorted(p for p in directory.rglob("*") if p.is_file() or p.is_symlink()) if directory.is_dir() else []
    if not files or any(p.is_symlink() for p in files):
        raise ValueError("Missing or redirected prepared data")
    listing = {p.relative_to(directory).as_posix(): file_sha256(p) for p in files}
    return sha256(json.dumps(listing, sort_keys=True).encode("utf-8"))


# Summary ------------------------------------------------------------------------------------

def label(record):
    if record.get("label"):
        return record["label"]
    if record.get("arm") == "commit" and record.get("commit"):
        return record.get("variant", "full") + "@" + record["commit"][:12]
    return record.get("arm", "unknown")


def _canonical(value):
    return None if value is None else json.dumps(value, sort_keys=True)


def run_flag(record, result):
    """ok, unverified (arm identity not proven), wrong_context, no_model_call, or stopped_early.

    wrong_context: the run's Egin checkpoint did not pin the plan's context ceiling and output
    cap, so the planned conditions were not met and the run is not counted as valid.

    stopped_early is a Blocked stop other than the step budget. It is usually a harness
    reliability failure (the grader measures this), not only infrastructure, so it stays in the
    grader's valid count and is reported separately."""
    if "session_identity_checked" in record and (not record["session_identity_checked"]
                                                 or record.get("first_message_matches_identity") is False):
        return "unverified"
    if record.get("context_pins_ok") is False:
        return "wrong_context"
    calls = (result.get("model_stats") or {}).get("model_calls") or 0
    summary = str(result.get("summary") or "")
    if not calls:
        return "no_model_call"
    # These benchmark arms report a used-up step budget as a plain Blocked; that is the expected end.
    if summary.startswith("Blocked:") and "turn budget exhausted" not in summary:
        return "stopped_early"
    return "ok"


SHARED = ("binary", "limits", "task_prompt", "inputs", "scripts")   # must match across arms
PER_ARM = ("agent_prompt", "first_message", "source")               # must match within an arm
SERIES = ("samples", "flags", "scores", "above_median", "evaluator_execution", "model_calls",
          "wall_seconds", "model_status")
COUNTS = ("runs", "valid", "crashed", "replaced", "no_model_call", "stopped_early", "unverified", "wrong_context",
          "duplicates",
          "receipt_mismatch")


def summarize(root, prefix):
    """Group B3/B5 runs by plan, competition and arm, ordered by sample. Read-only."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", prefix):
        raise ValueError("Run prefix must be a plain run-name prefix")
    intents, runs = root / "b5-intents", root / "runs"
    replaced = {p.stem for p in (intents / "reconciled").glob(prefix + "*.json")}
    names = {p.stem for p in intents.glob(prefix + "*.json")} | {
        p.name for p in runs.glob(prefix + "*") if (p / "b3.json").is_file()}
    groups, values = {}, {}
    for name in sorted(names):
        record, result = read_json(runs / name / "b3.json"), read_json(runs / name / "result.json")
        base = record if isinstance(record, dict) else read_json(intents / (name + ".json"))
        if not isinstance(base, dict):
            continue
        checkpoint = read_json(runs / name / "checkpoint.json") or {}
        config = (result or {}).get("config") or checkpoint.get("config") or {}
        competition = (base.get("competition") or config.get("competition")
                       or ("spaceship-titanic" if "public" in config else "unknown"))
        plan, arm = base.get("plan") or "-", label(base)
        match = re.search(r"-s(\d+)(?:-r\d+)?$", name)
        sample = base.get("sample") or (int(match.group(1)) if match else None)
        group = groups.setdefault((plan, competition, arm), {
            "plan": plan, "competition": competition, "arm": arm, "mixed": [],
            **{key: 0 for key in COUNTS}, **{key: [] for key in SERIES}})
        if name in replaced:
            group["replaced"] += 1  # listed, but its replacement is the sample that counts
            continue
        group["runs"] += 1
        seen = values.setdefault(("seen", plan, competition, arm), set())
        group["duplicates"] += sample is not None and sample in seen
        seen.add(sample)
        if not isinstance(record, dict) or not isinstance(result, dict):
            group["crashed"] += 1
            continue
        group["receipt_mismatch"] += checkpoint.get("result_sha256") != file_sha256(runs / name / "result.json")
        flag = run_flag(record, result)
        group["no_model_call"] += flag == "no_model_call"
        group["stopped_early"] += flag == "stopped_early"
        group["unverified"] += flag == "unverified"
        group["wrong_context"] += flag == "wrong_context"
        report = result.get("report") or {}
        valid = bool(report.get("valid_submission"))
        group["valid"] += valid and flag not in ("unverified", "wrong_context")  # the official grader count
        for key, value in zip(SERIES, (sample, flag, report.get("score") if valid else None,
                                       report.get("above_median") if valid else None,
                                       result.get("evaluator_execution"),
                                       (result.get("model_stats") or {}).get("model_calls"),
                                       result.get("wall_seconds"), result.get("model_status"))):
            group[key].append(value)
        observed = {"binary": record.get("binary_sha256") or config.get("binary_sha256"),
                    "limits": _canonical(record.get("limits")),
                    "task_prompt": record.get("task_instructions_sha256"),
                    "inputs": _canonical(record.get("inputs_sha256")),
                    "scripts": _canonical(record.get("scripts_sha256")),
                    "agent_prompt": record.get("agent_instructions_sha256"),
                    "first_message": record.get("first_message_sha256"),
                    "source": record.get("source_manifest_sha256")}
        for key, value in observed.items():
            scope = (plan, competition) if key in SHARED else (plan, competition, arm)
            if value is not None:
                values.setdefault((key, *scope), set()).add(value)
    for (plan, competition, arm), group in groups.items():
        group["mixed"] = [key for key in SHARED + PER_ARM if len(values.get(
            (key, plan, competition) if key in SHARED else (key, plan, competition, arm), ())) > 1]
        order = sorted(range(len(group["samples"])), key=lambda i: (group["samples"][i] is None,
                                                                    group["samples"][i] or 0))
        for key in SERIES:
            group[key] = [group[key][i] for i in order]
    return [groups[key] for key in sorted(groups)]


def _yes(value):
    return "Y" if value else "N"


def _cells(values, form=str):
    return ",".join("-" if v is None else form(v) for v in values)


NOTES = (("crashed", "crashed or unfinished"), ("replaced", "replaced"), ("no_model_call", "no_model_call"),
         ("stopped_early", "stopped_early"),
         ("unverified", "identity unverified"), ("wrong_context", "wrong context pins"), ("duplicates", "duplicate samples"),
         ("receipt_mismatch", "receipt mismatch"))


def render(groups):
    header = ("plan", "competition", "arm", "valid/runs", "samples", "flags", "scores", "above_median",
              "evaluator_exec", "model_calls", "wall_s", "model_status", "notes")
    rows = [header]
    for g in groups:
        notes = [f"{g[key]} {text}" for key, text in NOTES if g[key]]
        notes += ["mixed: " + ",".join(g["mixed"])] if g["mixed"] else []
        rows.append((g["plan"], g["competition"], g["arm"], f"{g['valid']}/{g['runs']}", _cells(g["samples"]),
                     _cells(g["flags"]), _cells(g["scores"], lambda v: f"{v:.5g}"),
                     _cells(g["above_median"], _yes),
                     ",".join("?" if v is None else _yes(v) for v in g["evaluator_execution"]),
                     _cells(g["model_calls"]), _cells(g["wall_seconds"], lambda v: f"{v:.0f}"),
                     _cells(g["model_status"]), "; ".join(notes)))
    widths = [max(len(str(row[i])) for row in rows) for i in range(len(header))]
    return "\n".join("  ".join(str(c).ljust(w) for c, w in zip(row, widths)).rstrip() for row in rows)
