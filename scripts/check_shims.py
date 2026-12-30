"""Ban re-export shims in src/amazonia.

A name imported only so that other modules (usually tests) can import it from here, or so that a
test can patch it here, is a shim: `# noqa: F401` on an import, or `import x  # noqa` kept as a
patch point. Shims hide where a name lives and let a refactor break a caller far from the change.

    python scripts/check_shims.py [package-directory]

The fix is always one of two things: import the name from the module that defines it, and patch
a name in the module that uses it (monkeypatch.setattr on the using module's own attribute).
"""
import ast
import io
import re
import sys
import tokenize
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "src" / "amazonia"
NOQA = re.compile(r"^#\s*noqa\b(?:\s*:\s*([A-Z]+[0-9]+(?:[ ,]+[A-Z]+[0-9]+)*))?",
                  re.IGNORECASE)
FIX = ("import the name from the module that defines it, and patch a name in the module that uses it "
       "(delete the re-export or the `# noqa`)")


def scan(package=PACKAGE):
    """Find unused-import suppressions and blanket suppressions on import statements."""
    package = Path(package)
    found = []
    for path in sorted(package.rglob("*.py")):
        source = path.read_text(encoding="utf-8-sig")
        imports = {number for node in ast.walk(ast.parse(source))
                   if isinstance(node, (ast.Import, ast.ImportFrom))
                   for number in range(node.lineno, node.end_lineno + 1)}
        tokens = tokenize.generate_tokens(io.StringIO(source).readline)
        for token in tokens:
            line = token.start[0]
            if token.type != tokenize.COMMENT or line not in imports:
                continue
            match = NOQA.match(token.string)
            if match and (match[1] is None or "F401" in re.findall(r"[A-Z]+[0-9]+", match[1].upper())):
                found.append((path.relative_to(package), line, token.line.strip()))
    return found


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    found = scan(Path(argv[0]) if argv else PACKAGE)
    for name, number, text in found:
        print(f"{name}:{number}: re-export shim: {text}", file=sys.stderr)
    if found:
        print(f"{len(found)} shim(s): {FIX}", file=sys.stderr)
        return 1
    print("no re-export shims")
    return 0


if __name__ == "__main__":
    sys.exit(main())
