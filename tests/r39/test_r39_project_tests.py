import sys
import pytest
from amazonia import cli as amazonia_cli
from amazonia import managed_code
from amazonia import project_tests
from amazonia.project_tests import default_tests, with_default_tests
from amazonia.project_tests_cli import set_tests
from amazonia.storage import Blocked
from r39.test_r39_continuation import repo  # noqa: F401 (r39, not tests.r39; the home fixture comes from conftest)

ARGV = ['python', '-m', 'pytest', '-q']
BASE = {'project': 'repo-1', 'write': True, 'objective': 'x'}

def test_set_and_read_default(home, repo):
    set_tests(home.store, 'repo-1', ARGV)
    assert default_tests(home.store, 'repo-1') == [ARGV]

def test_unregistered_project_is_refused(home):
    with pytest.raises(Blocked):
        set_tests(home.store, 'nope', ARGV)

def test_fill_only_when_write_and_no_tests_and_runtime(home, repo, monkeypatch):
    set_tests(home.store, 'repo-1', ARGV)
    monkeypatch.setattr(managed_code, 'test_runtime_available', lambda store: True)
    assert with_default_tests(home.store, BASE)['preflight_tests'] == [ARGV]
    for changed in ({'write': False}, {'preflight_tests': [['python', '-c', 'pass']]}, {'reproduction_test': {'test': 1, 'exit_code': 1}}):
        params = {**BASE, **changed}
        assert with_default_tests(home.store, params) == params

def test_no_runtime_keeps_no_tests_and_notes_it(home, repo, monkeypatch):
    set_tests(home.store, 'repo-1', ARGV)
    monkeypatch.setattr(managed_code, 'test_runtime_available', lambda store: False)
    assert with_default_tests(home.store, BASE) == BASE
    assert 'tests_note' in project_tests.tests_note(home.store, 'code_task', BASE)
    assert project_tests.tests_note(home.store, 'code_task', {**BASE, 'preflight_tests': [ARGV]}) == {}

def test_no_note_without_a_default(home, repo):
    assert project_tests.tests_note(home.store, 'code_task', BASE) == {}
    assert project_tests.tests_note(home.store, 'register_project', BASE) == {}

def run(monkeypatch, home, *argv, tty, answer):
    monkeypatch.setattr(sys.stdin, 'isatty', lambda: tty, raising=False)
    monkeypatch.setattr('builtins.input', lambda prompt='': answer)
    monkeypatch.setattr(sys, 'argv', ['amazonia', 'project', '--state', str(home.store.root), *argv])
    return amazonia_cli.main()

def test_cli_sets_only_after_y_in_a_terminal(home, repo, monkeypatch):
    assert run(monkeypatch, home, 'set-tests', 'repo-1', '--', *ARGV, tty=False, answer='y') == 1
    assert run(monkeypatch, home, 'set-tests', 'repo-1', '--', *ARGV, tty=True, answer='n') == 1
    assert default_tests(home.store, 'repo-1') == []
    assert run(monkeypatch, home, 'set-tests', 'repo-1', '--', *ARGV, tty=True, answer='y') == 0
    assert default_tests(home.store, 'repo-1') == [ARGV]
    assert run(monkeypatch, home, 'clear-tests', 'repo-1', tty=True, answer='y') == 0
    assert default_tests(home.store, 'repo-1') == []


def test_only_the_terminal_can_set_defaults(home):
    """No tool spec, action or chat command reaches set_tests: only project_tests.cli calls it."""
    import json
    import re
    from pathlib import Path
    from amazonia.action_dispatch import ACTIONS
    from amazonia.actions import Actions
    from amazonia.core_tools import create_tools
    from amazonia.egin_bridge import Capabilities
    from amazonia.storage import digest
    from r39.test_r39_continuation import HOME_SPECS_SHA256
    specs = Capabilities(create_tools(home, Actions(home), "binding")).specs
    assert digest(specs) == HOME_SPECS_SHA256
    assert "set-tests" not in json.dumps(specs) and not [a for a in ACTIONS if "test" in a and "default" in a]
    source = Path(project_tests.__file__).parent
    callers = {p.name for p in source.rglob("*.py") if re.search(r"\bset_tests\(", p.read_text(encoding="utf-8"))}
    assert callers == {"project_tests_cli.py"}
    imports = re.compile(r"^\s*(from \S+ import .*\bproject_tests_cli\b|import .*project_tests_cli)", re.M)
    importers = {p.name for p in source.rglob("*.py") if imports.search(p.read_text(encoding="utf-8"))}
    assert importers == {"cli.py", "cli_internal.py"}
