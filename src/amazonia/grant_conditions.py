"""F2.2 security review: execution-time conditions for auto-running under a class grant.

Each check fails closed: any doubt, missing value or error means "ask the owner".
- visual_review (F3.4): only a stored loopback Ollama model; NaviGator would send the image away.
- code_task, investigate_code: every model route the run could use is free and local
  (the covered_routes.free_route rule: loopback Ollama, no cloud tag) or the NaviGator BYOK route,
  the owner's authorized free route. Any other provider might be paid, so it asks.
- code_task with preflight_tests or a reproduction_test (R39 deep fix 6):
  also the test_worktree sandbox rule below.
- test_worktree: on Home it runs only in the managed Docker `--network=none` sandbox; a custom
  AMAZONIA_TEST_SANDBOX wrapper (or its pin alone) asks, because its isolation is unknown.
- browser_check: needs no condition. It runs an offline Chromium context
  (`offline=True`, every request routed to the approved files, host resolution mapped to
  NOTFOUND), so it cannot reach the network.
- search_literature, search_repositories (F2.3): every string in the parameters (the
  `query` sent to Europe PMC and Crossref, or to GitHub) passes `public_query`. research_dossier
  and investigate_dossier never auto-run (action_effects.NEVER_AUTO).
After any egress-query action the user turn is tainted (user_turn.taint_after_egress) and
class_grants.find auto-runs nothing more until the next user message.
"""
from __future__ import annotations

import os
import re
import unicodedata
from urllib.parse import urlsplit


def _navigator(selection) -> bool:
    from .egin_runtime import endpoint_url
    from .providers import NAVIGATOR_URL, parse_model
    provider, _ = parse_model(selection)
    return provider == "byok" and urlsplit(endpoint_url(selection)).hostname == urlsplit(NAVIGATOR_URL).hostname


def _local(selection) -> bool:
    """covered_routes.free_route, restated: that module is outside the capability import
    closure and its bare raises must not enter it (tests/r39/test_r39_bare_raises.py)."""
    import re
    from .egin_runtime import LOCAL_URL
    return (selection.startswith("ollama-local:") and re.search(r"[:-]cloud$", selection, re.I) is None
            and urlsplit(LOCAL_URL).hostname in {"127.0.0.1", "localhost", "::1"})


def _free(selection) -> bool:
    try:
        return isinstance(selection, str) and (_local(selection) or _navigator(selection))
    except Exception:  # noqa: BLE001 - an unparsable route might be paid: ask
        return False


def free_model_route(home, store, parameters) -> bool:
    """True only when the model the proposal fixed is free (see module doc).

    F3.4: only the model stored in the prepared contract counts (Actions.propose resolves it
    for code_task; prepare_investigation and prepare_review for investigate_code and
    visual_review); nothing is re-resolved here, so no stored model asks."""
    chosen = parameters.get("model") if isinstance(parameters, dict) else None
    return _free(chosen)


def code_task_route_and_sandbox(home, store, parameters):
    """code_task: a free model route;
with approved tests, also the managed offline sandbox that test_worktree requires."""
    if not free_model_route(home, store, parameters):
        return False
    tests = isinstance(parameters, dict) and \
        (parameters.get("preflight_tests") or parameters.get("reproduction_test"))
    return not tests or offline_test_sandbox(home, store, parameters)


def loopback_model_route(home, store, parameters) -> bool:
    """F3.4 visual_review: the image leaves the machine on any remote route, free or not,
    so only a stored loopback Ollama model auto-runs."""
    chosen = parameters.get("model") if isinstance(parameters, dict) else None
    try:
        return isinstance(chosen, str) and _local(chosen)
    except Exception:  # noqa: BLE001 - unparsable: ask
        return False


def offline_test_sandbox(home, store, parameters) -> bool:
    """True when test_worktree would use the managed --network=none Docker sandbox on Home."""
    if os.environ.get("AMAZONIA_TEST_SANDBOX") or os.environ.get("AMAZONIA_TEST_SANDBOX_SHA256"):
        return False
    from .managed_code import is_remote
    try:
        return not is_remote(store)
    except Exception:  # noqa: BLE001
        return False


# F2.3 query check: conservative, fail closed; a refusal only means a y/N.
MAX_QUERY = 300
_DATA_EXT = (r"fastq|fq|bam|bai|sam|cram|vcf|bcf|gtf|gff|gff3|bed|bigwig|bw|fa|fasta|fna|faa"
             r"|h5|h5ad|loom|mtx|csv|tsv|txt|xlsx?|parquet|npy|npz|rds|rdata|gz|bz2|zip|tar|json"
             r"|ya?ml|py|r|ipynb|pdf|docx?|log|out|err|sh|slurm|sbatch")
_LEAKY = [
    re.compile(r"[/\\~]|\b[a-z]:", re.I),                              # paths, drives, home
    re.compile(r"\.(" + _DATA_EXT + r")\b", re.I),                       # data file extensions
    re.compile(r"\b[a-z]{2,}(?:[._-]?\d{3,}|\s(?!(?:19|20)\d\d(?!\d))\d{3,})", re.I),  # "review 2024" ok                      # sample IDs, accessions
    re.compile(r"\b\d{3,}[a-z]+\b", re.I),                               # 1234AB
    re.compile(r"(?<!\d)(?!(?:19|20)\d\d(?!\d))\d{4,}"),                   # 4+ digits, not a year
    re.compile(r"\b(?=\w*\d)(?=\w*[a-z])\w{10,}\b", re.I),              # long alphanumerics
    re.compile(r"@"),                                                     # email addresses
    re.compile(r"\b[0-9a-f]{16,}\b", re.I),                               # hex digests, keys
    re.compile(r"[A-Za-z0-9+/=_-]{24,}"),                                 # base64-like runs
]
_PROJECT_COLLECTIONS = ("projects", "autonomous_projects", "autonomous_home_projects")


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _strings(item)


_COMMON_PARTS = {"home", "users", "user", "data", "src", "projects", "project", "documents",
                 "desktop", "downloads", "repos", "repositories", "git", "work", "workspace",
                 "code", "tmp", "temp", "scratch", "mnt", "var", "opt", "srv", "volumes",
                 "onedrive", "appdata", "local", "shared", "share", "storage", "research", "lab",
                 "results", "analysis", "scripts"}
# 6+ letter name tokens that are ordinary words and may appear in a public query.
_COMMON_WORDS = {"analysis", "project", "projects", "results", "research", "genome", "genomes",
                 "genomic", "genomics", "variant", "variants", "single", "sequencing", "assembly",
                 "pipeline", "workflow", "rnaseq", "protein", "expression", "cancer", "benchmark",
                 "pilot", "review", "public", "dataset", "datasets"}


def _compact(text):
    return re.sub(r"[\W_]+", "", text.casefold())


def _private_names(store) -> set[str]:
    """Registered project IDs and every uncommon component of every path in their records."""
    names = set()
    for collection in _PROJECT_COLLECTIONS:
        for record in store.items(collection):
            if not isinstance(record, dict):
                continue
            found = [record.get("id")]
            for text in _strings(record):
                if "/" in text or "\\" in text:
                    found += [part for part in re.split(r"[/\\]", text) if len(_compact(part)) >= 3
                              and not re.fullmatch(r"[a-z]:", part.strip(), re.I)]
            # A name that is a common word or path part (`rnaseq`, `data`) is not private.
            names |= {n.strip() for n in found if isinstance(n, str) and n.strip()
                      and _compact(n) not in _COMMON_PARTS | _COMMON_WORDS}
    return names


def _names_in(text, names) -> bool:
    """Names of 6+ characters after removing separators match as a separator-free substring,
    so `hexaploid wheat-pilot` still matches `Hexaploid_Wheat_Pilot`. Shorter names (`rna`,
    a username) match only as whole words, with any separators between their parts. Each
    uncommon 6+ character token of a name is refused on its own."""
    folded = text.casefold()
    query = _compact(text)
    for name in names:
        whole, parts = _compact(name), re.findall(r"[a-z0-9]+", name.casefold())
        if len(whole) >= 6 and whole in query:
            return True
        if parts and re.search(r"(?<![a-z0-9])" + r"[\W_]*".join(parts) + r"(?![a-z0-9])", folded):
            return True
        if any(len(t) >= 6 and t not in _COMMON_WORDS and t in query
               for t in re.findall(r"[a-z0-9]+", name.casefold())):
            return True
    return False


def public_query(text, names) -> bool:
    """True only if `text` may leave the machine without a y/N (module doc, docs/R39_PLAN F2.3).

    NFKC first (fullwidth `／` becomes `/`); then anything outside printable ASCII is refused,
    which covers zero-width characters, homoglyphs and diacritics; then URL-encoding."""
    if not isinstance(text, str):
        return False
    text = unicodedata.normalize("NFKC", text)
    if not text.strip() or len(text) > MAX_QUERY or any(not " " <= c <= "~" for c in text):
        return False
    if re.search(r"%[0-9a-f]{2}", text, re.I) or any(rule.search(text) for rule in _LEAKY):
        return False
    return not _names_in(text, names)


def public_egress(home, store, parameters) -> bool:
    """Every outgoing string passes public_query; any error asks."""
    try:
        texts = list(_strings(parameters))
        names = _private_names(store)
        return bool(texts) and all(public_query(t, names) for t in texts)
    except Exception:  # noqa: BLE001 - an unreadable registry might hide a name: ask
        return False


CONDITIONS = {
    "search_literature": public_egress,
    "search_repositories": public_egress,
    "code_task": code_task_route_and_sandbox,
    "investigate_code": free_model_route,
    "test_worktree": offline_test_sandbox,
    "visual_review": loopback_model_route,  # F3.4: the artifact stays on this machine
}


def holds(home, store, action, parameters) -> bool:
    check = CONDITIONS.get(action)
    return True if check is None else bool(check(home, store, parameters))
