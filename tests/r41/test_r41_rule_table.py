"""AGENTS.md's rule table names only real gates, source files and tests, and every gate has a row.

A table that names a check which has since moved is the failure this guards against.
"""
import ast
import importlib.util
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HEADER = "| Rule | Enforced by | Proof |"
SEPARATOR = "|---|---|---|"
TOKEN = re.compile(r"`([^`]+)`")
PROOF = re.compile(r"^(tests/[\w/]+\.py)::(\w+)$")
NO_TABLE = f"AGENTS.md has no rule table with the header `{HEADER}` and separator `{SEPARATOR}`"


def gate_names():
    spec = importlib.util.spec_from_file_location("ci_gates", ROOT / "scripts/ci_gates.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return {name for name, _, _ in module.GATES}


def functions_in(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}


def table_rows(text):
    """(line number, cells) for each row under the rule-table header, or None without one."""
    if f"{HEADER}\n{SEPARATOR}" not in text:
        return None
    lines = text.splitlines()
    start = lines.index(HEADER) + 2
    rows = []
    for index in range(start, len(lines)):
        if not lines[index].startswith("|"):
            break
        cells = [cell.strip() for cell in lines[index].strip().strip("|").split("|")]
        rows.append((index + 1, cells))
    return rows


def problems(text, gates=None, root=ROOT):
    """Every way the table disagrees with the gates, the source tree and the test files."""
    gates = gate_names() if gates is None else gates
    rows = table_rows(text)
    if rows is None:
        return [NO_TABLE]
    found, covered = [], set()
    for number, cells in rows:
        if len(cells) != 3 or not all(cells):
            found.append(f"line {number}: a rule row needs three non-empty cells, got {cells!r}")
            continue
        rule, enforced, proof = cells
        label = f"line {number} ({rule})"
        enforcers = TOKEN.findall(enforced)
        if not enforcers:
            found.append(f"{label}: Enforced by names no gate or source path in backticks")
        for token in enforcers:
            if "/" in token or token.endswith(".py"):
                if not (root / token).exists():
                    found.append(f"{label}: source path `{token}` does not exist")
            elif token not in gates:
                found.append(f"{label}: `{token}` is not a gate in GATES")
            else:
                covered.add(token)
        proofs = TOKEN.findall(proof)
        if not proofs:
            found.append(f"{label}: Proof names no test in backticks")
        for token in proofs:
            match = PROOF.match(token)
            if not match:
                found.append(f"{label}: proof `{token}` is not written tests/<path>.py::<test>")
                continue
            path, name = match.groups()
            if not (root / path).is_file():
                found.append(f"{label}: test file `{path}` does not exist")
            elif name not in functions_in(root / path):
                found.append(f"{label}: `{name}` is not a test function in {path}")
    for gate in sorted(gates - covered):
        found.append(f"gate `{gate}` in GATES has no row in the rule table")
    return found


AGENTS = (ROOT / "AGENTS.md").read_text(encoding="utf-8")


def replaced(old, new):
    assert AGENTS.count(old) == 1, old
    return AGENTS.replace(old, new)


def test_every_rule_names_a_real_gate_source_and_test():
    assert problems(AGENTS) == []


def test_every_gate_in_gates_has_a_row():
    for gate in sorted(gate_names()):
        assert f"`{gate}`" in AGENTS, f"gate `{gate}` has no row"


@pytest.mark.parametrize("text, expected", [
    (replaced("::test_docs_are_current_and_the_check_names_the_fix`",
              "::test_docs_were_checked_under_an_old_name`"),
     "`test_docs_were_checked_under_an_old_name` is not a test function"),
    (replaced("`src/amazonia/events.py`", "`src/amazonia/event_stream.py`"),
     "source path `src/amazonia/event_stream.py` does not exist"),
    (replaced("gates `shims`, `architecture`", "gates `shim-check`, `architecture`"),
     "`shim-check` is not a gate in GATES"),
])
def test_a_stale_name_is_reported_with_its_row(text, expected):
    found = problems(text)
    assert any(expected in item for item in found), found


def test_a_renamed_proof_names_its_row_and_the_missing_test():
    text = replaced("`tests/r41/test_r41_action_registry.py::test_docs_are_current_and_the_check_names_the_fix`",
                    "`tests/r41/test_r41_action_registry.py::test_docs_are_current_under_the_old_name`")
    found = problems(text)
    assert len(found) == 1, found
    assert "Action docs are generated" in found[0]
    assert "`test_docs_are_current_under_the_old_name` is not a test function" in found[0]


def test_a_gate_without_a_row_is_reported():
    text = "\n".join(line for line in AGENTS.splitlines() if "gate `history`" not in line)
    assert "gate `history` in GATES has no row in the rule table" in problems(text)


def test_an_empty_cell_is_reported_with_its_row():
    text = replaced(SEPARATOR, f"{SEPARATOR}\n| Empty row | `scripts/ci_gates.py` |  |")
    found = problems(text)
    assert any("line" in item and "three non-empty cells" in item for item in found), found


def test_a_missing_table_is_reported():
    assert problems("# Working on AMAZONIA\n") == [NO_TABLE]
