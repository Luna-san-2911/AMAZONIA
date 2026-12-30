"""Ban historical comments: comments and docstrings say what is true now and why.

Release and phase labels, dates and notes about what an earlier version did age badly and
point at nothing a reader can open. History belongs in git and in docs/.

Scanned: COMMENT tokens and docstrings (module, class, function) of src/amazonia, tests
and scripts. String literals that are not docstrings are data and are not scanned. A file
that cannot be parsed is a failure, never a silent pass.

Exceptions: none. A match inside a comment or docstring is rewritten, not excused.

    python scripts/history_check.py    fail on any match or unreadable Python file
"""
import argparse
import ast
import io
import re
import sys
import tokenize
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCANNED = ("src/amazonia", "tests", "scripts")
LABELS = re.compile(r"\bR\d{1,3}\b|\b[PFB]\d+\.\d+\b|\b20\d\d-\d\d-\d\d\b")
PHRASES = re.compile(r"previous release|measured on|owner decision|dogfood|\b(?:phase|wave) \d", re.IGNORECASE)
FIX = "say what is true now; history goes to git or docs/"
UNREADABLE = "unreadable Python"
UNREADABLE_FIX = "fix the syntax or encoding problem it names so the history check can read the file"


def matches(text):
    """Matched strings of one line of comment or docstring text: labels are case-sensitive, phrases are not."""
    return [hit.group(0) for pattern in (LABELS, PHRASES) for hit in pattern.finditer(text)]


def comment_hits(source):
    """(line, text) for each match in a comment token. Tokenize errors propagate."""
    hits = []
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.COMMENT:
            hits.extend((token.start[0], word) for word in matches(token.string))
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
    """All hits of one module source, sorted by line. Raises when the source cannot be parsed."""
    tree = ast.parse(source)
    return sorted(set(comment_hits(source) + docstring_hits(tree)))


def python_files(root):
    for top in SCANNED:
        yield from sorted((Path(root) / top).rglob("*.py"))


def error_line(error):
    """The line a parse or tokenize error names, or 1 when it names none."""
    if isinstance(error, tokenize.TokenError) and len(error.args) > 1:
        return error.args[1][0]
    return getattr(error, "lineno", None) or 1


def scan(root=ROOT):
    """{relative path: [(line, text), ...]} for every file with a match or that cannot be read as Python."""
    found = {}
    for path in python_files(root):
        name = path.relative_to(root).as_posix()
        try:
            hits = scan_source(path.read_text(encoding="utf-8-sig"))
        except (SyntaxError, ValueError, tokenize.TokenError) as error:
            hits = [(error_line(error), UNREADABLE)]
        if hits:
            found[name] = hits
    return found


def report(found):
    lines = []
    for name, hits in sorted(found.items()):
        lines.append(f"{name}: {len(hits)} historical reference(s)")
        for line, word in hits:
            fix = UNREADABLE_FIX if word == UNREADABLE else FIX
            lines.append(f"{name}:{line}: {word!r}: {fix}")
    return "\n".join(lines)


def main(argv=None, root=ROOT):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.parse_args(argv)
    found = scan(root)
    if found:
        print(report(found), file=sys.stderr)
        return 1
    print("history check: no historical references")
    return 0


if __name__ == "__main__":
    sys.exit(main())
