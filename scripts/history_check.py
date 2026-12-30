"""Ban historical comments: comments and docstrings say what is true now and why.

Release and phase labels, dates and notes about what an earlier version did age badly and
point at nothing a reader can open. History belongs in git and in docs/.

Scanned: COMMENT tokens and docstrings (module, class, function) of src/amazonia, tests
and scripts. String literals that are not docstrings are data and are not scanned.

The baseline (tests/fixtures/history_baseline.json) stores today's match count per file
and only ratchets down:

    python scripts/history_check.py            fail when a file has more matches than its baseline
    python scripts/history_check.py --update   lower the baseline to today's counts (never raises it)
    python scripts/history_check.py --strict   ignore the baseline: any match fails

Exceptions: none. A match inside a comment or docstring is rewritten, not excused.
"""
import argparse
import ast
import io
import json
import re
import sys
import tokenize
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "tests" / "fixtures" / "history_baseline.json"
SCANNED = ("src/amazonia", "tests", "scripts")
LABELS = re.compile(r"\bR\d{1,3}\b|\b[PFB]\d+\.\d+\b|\b20\d\d-\d\d-\d\d\b")
PHRASES = re.compile(r"previous release|measured on|owner decision", re.IGNORECASE)
FIX = "say what is true now; history goes to git or docs/"


def matches(text):
    """Matched strings of one line of comment or docstring text: labels are case-sensitive, phrases are not."""
    return [hit.group(0) for pattern in (LABELS, PHRASES) for hit in pattern.finditer(text)]


def comment_hits(source):
    """(line, text) for each match in a comment token."""
    hits = []
    try:
        for token in tokenize.generate_tokens(io.StringIO(source).readline):
            if token.type == tokenize.COMMENT:
                hits.extend((token.start[0], word) for word in matches(token.string))
    except (tokenize.TokenError, IndentationError):
        pass
    return hits


def docstring_hits(tree):
    """(line, text) for each match in a module, class or function docstring."""
    hits = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        first = node.body[0] if node.body else None
        if not (isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)):
            continue
        for offset, line in enumerate(first.value.value.splitlines()):
            hits.extend((first.value.lineno + offset, word) for word in matches(line))
    return hits


def scan_source(source):
    """All hits of one module source, sorted by line."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    return sorted(set(comment_hits(source) + docstring_hits(tree)))


def python_files(root):
    for top in SCANNED:
        yield from sorted((Path(root) / top).rglob("*.py"))


def scan(root=ROOT):
    """{relative path: [(line, text), ...]} for every file with a match."""
    found = {}
    for path in python_files(root):
        hits = scan_source(path.read_text(encoding="utf-8-sig"))
        if hits:
            found[path.relative_to(root).as_posix()] = hits
    return found


def load_baseline(path=BASELINE):
    path = Path(path)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def violations(found, baseline, strict=False):
    """Files whose match count rose above the baseline (every match when strict)."""
    return {name: hits for name, hits in found.items()
            if len(hits) > (0 if strict else baseline.get(name, 0))}


def report(bad, baseline, strict):
    lines = []
    for name, hits in sorted(bad.items()):
        allowed = 0 if strict else baseline.get(name, 0)
        lines.append(f"{name}: {len(hits)} historical reference(s), {allowed} allowed")
        lines.extend(f"  {name}:{line}: {word!r}: {FIX}" for line, word in hits)
    return "\n".join(lines)


def updated(found, baseline):
    """Baseline counts lowered to today's; a file never rises and never joins a non-empty baseline."""
    if not baseline:
        return {name: len(hits) for name, hits in sorted(found.items())}
    return {name: min(len(found.get(name, [])), count) for name, count in sorted(baseline.items())
            if found.get(name)}


def main(argv=None, root=ROOT, baseline_path=BASELINE):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--update", action="store_true", help="lower the baseline (never raises it)")
    parser.add_argument("--strict", action="store_true", help="ignore the baseline")
    args = parser.parse_args(argv)
    found = scan(root)
    baseline = load_baseline(baseline_path)
    if args.update:
        Path(baseline_path).write_text(json.dumps(updated(found, baseline), indent=1, sort_keys=True) + "\n",
                                       encoding="utf-8")
    bad = violations(found, load_baseline(baseline_path) if args.update else baseline, args.strict)
    if bad:
        print(report(bad, baseline, args.strict), file=sys.stderr)
        return 1
    print(f"history check: {sum(len(h) for h in found.values())} baselined reference(s) in {len(found)} file(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
