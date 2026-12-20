"""Local hybrid retrieval. Concept matching augments, never expands, the chosen scope."""
from collections import defaultdict
import re
import time

from .storage import digest

# Small offline vocabulary for common engineering concepts. No notes leave Home for indexing.
_CONCEPTS = (
    "directory folder filepath filesystem pathlib path",
    "portable portability platform crossplatform windows posix",
    "authentication authenticate login credentials signon",
    "scheduler queue slurm sbatch scheduling",
    "latency performance profiling benchmark slowdown throughput",
    "failure failed error crash exception broken",
    "recover recovery retry restart resume reconnect interrupted",
    "tests testing pytest regression unittest",
    "checksum integrity hash sha256 digest",
    "configuration config settings configure",
    "deployment deploy release installation install",
    "dependencies dependency packages environment",
    "memory ram oom allocation",
    "approval permission authorization consent",
    "duplicate repeated replay idempotent",
    "structure architecture design layout",
    "style convention conventions formatting",
    "method methodology protocol procedure",
)
_GROUP = {word: i for i, group in enumerate(_CONCEPTS) for word in group.split()}
_STOP = set("the for and with this that have are from you how should when what about please can our".split())


def terms(text):
    return list(dict.fromkeys(word for word in re.findall(r"[^\W_]+", text.casefold())
                              if word not in _STOP))[:32]


def related(words):
    return sorted({w for word in words if word in _GROUP
                   for w in _CONCEPTS[_GROUP[word]].split()} - set(words))[:48]


def rank_guidance(rows, query, project):
    """Collapse equivalent advice, flag conflicting active guidance, retain its provenance."""
    words = set(terms(query))
    concepts = set(related(words))
    groups = defaultdict(list)
    for row in rows:
        groups[" ".join(row["trigger"].casefold().split())].append(row)
    ranked = []
    now = time.time()
    for trigger, group in groups.items():
        local = [row for row in group if row["project"] == project]
        candidates = local or group
        conflicts = len({" ".join(r["action"].casefold().split()) for r in candidates}) > 1
        seen = set()
        for row in sorted(candidates, key=lambda x: x["updated_at"], reverse=True):
            key = " ".join(row["action"].casefold().split())
            if key in seen:
                continue
            seen.add(key)
            tokens = set(terms(trigger + " " + key))
            matches = 3 * len(words & tokens) + len(concepts & tokens)
            support = len(set(row["evidence"])) if row["source"] == "verified" else 0
            age = max(0, now - row["updated_at"]) / 86400
            score = matches + min(support, 3) * .2 + .2 / (1 + age / 30)
            ranked.append((score, {**row, "conflict": conflicts, "relevant": bool(matches),
                                   "confidence": "conflicting" if conflicts else
                                   "corroborated" if support >= 2 else "observed" if support else "feedback",
                                   "sources": [x["revision"] for x in candidates
                                               if " ".join(x["action"].casefold().split()) == key]}))
    return [r for _, r in sorted(ranked, key=lambda pair: (-pair[0], pair[1]["id"]))]


def hybrid_hits(db, rows, query):
    """Fuse lexical and concept ranks. A recent edit breaks close ties only."""
    words = terms(query) or list(dict.fromkeys(re.findall(r"[^\W_]+", query.casefold())))[:32]
    scores, hits = defaultdict(float), {}
    for weight, keys in ((1, words), (.68, related(words))):
        if not keys:
            continue
        matches = db.execute(
            "SELECT label, sha, snippet(notes, 2, '', '', ' ... ', 32) "
            "FROM notes WHERE notes MATCH ? ORDER BY bm25(notes, 0, 4, 1, 0), label LIMIT 48",
            (" OR ".join(f'"{word}"' for word in keys),))
        for index, (label, sha, excerpt) in enumerate(matches):
            hits.setdefault(label, (sha, excerpt))
            scores[label] += weight / (8 + index)
    now = time.time()
    for label in scores:
        age = max(0, now - rows[label][0][0] / 1e9) / 86400
        scores[label] += .009 / (1 + age / 30)
    return [(label, *hits[label]) for label in sorted(hits, key=lambda x: (-scores[x], x))[:24]]


def workflow_drafts(store, project, evidence):
    """Group independent, approved successes by procedure. Never copy prompts, logs or arguments."""
    groups = defaultdict(list)
    for ref in evidence:
        if ref["type"] != "verified_outcome" or not ref["id"].startswith("proposal:"):
            continue
        row = store.get("proposals", ref["id"][9:], {})
        if row.get("status") != "completed" or row.get("verification", {}).get("status") != "verified":
            continue
        params, result = row["parameters"], row["result"]
        if row["action"] == "code_task" and params["project"] == project:
            check = result.get("preflight") or {}
            commands = params.get("preflight_tests")
        elif row["action"] == "test_worktree" and store.get("worktrees", params["key"], {}).get("project") == project:
            check = result
            commands = [params.get("argv")]
        else:
            continue
        if (not check.get("passed") or not commands or not check.get("worktree_sha256")
                or row["verification"].get("result_sha256") != digest(result)):
            continue
        procedure = digest([project, row["action"], commands])
        groups[procedure].append((ref["id"], check["worktree_sha256"], len(commands)))
    drafts = []
    existing = {r["name"] for r in store.items("instincts") if r["project"] == project and r["role"] == "code"}
    for procedure, items in groups.items():
        name = "workflow-" + procedure[:16]
        distinct = {item[1]: item for item in items}
        if name in existing or len(distinct) < 2:
            continue
        items = list(distinct.values())
        drafts.append({"name": name, "role": "code", "project": project,
                       "operation": "record", "source": "verified", "expected_revision": "",
                       "trigger": "When repeating the validated check sequence " + procedure[:16],
                       "action": f"Inspect the {items[0][2]} approved checks in the referenced receipts, "
                                 "confirm their inputs and scope on the current revision, then request a fresh "
                                 "isolated run. Check that tests ran and the candidate stayed unchanged. "
                                 "If a check fails, diagnose the failure and rerun the full approved suite after repair.",
                       "evidence": [item[0] for item in items[-6:]]})
    return drafts
