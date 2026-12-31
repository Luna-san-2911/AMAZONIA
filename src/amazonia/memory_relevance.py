"""Local hybrid retrieval. Concept matching augments, never expands, the chosen scope."""
from collections import defaultdict
import re
import time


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
