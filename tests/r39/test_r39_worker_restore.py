import sys
import json
import re
from pathlib import Path
import pytest
from amazonia import cli, project_worker as worker
from amazonia.action_dispatch import ACTIONS
from amazonia.actions import Actions
from amazonia.core_tools import create_tools
from amazonia.egin_bridge import Capabilities
from amazonia.storage import Blocked, digest
from amazonia.worker_restore import restore
from r38.conftest import binary  # noqa: F401
from r39.test_r39_continuation import HOME_SPECS_SHA256, key, repo, run, scripted  # noqa: F401


def run_cli(monkeypatch, home, *argv, tty, answer):
    """Helper like the one in test_r39_worker_settle.py."""
    import builtins
    prompts = []
    def mock_input(prompt):
        prompts.append(prompt)
        return answer
    monkeypatch.setattr(builtins, 'input', mock_input)
    class Stdin:
        def isatty(self):
            return tty
    monkeypatch.setattr(sys, 'stdin', Stdin())
    monkeypatch.setattr(sys, 'argv', ['amazonia', 'code-task', 'restore', *argv, '--state', str(home.store.root)])
    return cli.main(), prompts


def test_restore_puts_back_the_run_copy(home, repo, scripted):
    first = run(home, 'Alpha first step')
    root = Path(first['worktree']['path'])
    (root / 'alpha.txt').write_text('broken')
    restore(home.store, key(), 0, 'alpha.txt')
    assert (root / 'alpha.txt').read_text() == 'Alpha first step' + chr(10)


def test_restore_refuses_unknown_runs_and_paths_outside(home, repo, scripted):
    run(home, 'Alpha first step')  # create a snapshot
    with pytest.raises(Blocked):
        restore(home.store, key(), 5, 'alpha.txt')
    with pytest.raises(Blocked):
        restore(home.store, key(), 0, '../x.txt')


def test_cli_restores_only_after_y(home, repo, scripted, monkeypatch):
    first = run(home, 'Alpha first step')
    root = Path(first['worktree']['path'])
    (root / 'alpha.txt').write_text('broken')
    code, asked = run_cli(monkeypatch, home, key(), '--run', '0', '--path', 'alpha.txt', tty=True, answer='n')
    assert code == 1 and (root / 'alpha.txt').read_text() == 'broken'
    # non-interactive
    code, asked = run_cli(monkeypatch, home, key(), '--run', '0', '--path', 'alpha.txt', tty=False, answer='y')
    assert code == 1 and asked == []
    # interactive with y
    code, asked = run_cli(monkeypatch, home, key(), '--run', '0', '--path', 'alpha.txt', tty=True, answer='y')
    assert code == 0
    assert '[y/N]' in asked[0]
    assert (root / 'alpha.txt').read_text() == 'Alpha first step' + chr(10)


def test_no_model_surface_can_restore(home):
    specs = Capabilities(create_tools(home, Actions(home), 'binding')).specs
    assert digest(specs) == HOME_SPECS_SHA256
    text = json.dumps(specs).lower()
    assert 'snapshot' not in text and 'code-task' not in text
    assert not [name for name in ACTIONS if 'restore' in name or 'snapshot' in name]
    source = Path(worker.__file__).parent
    importers = {p.name for p in source.rglob('*.py') if re.search(r'worker_restore', p.read_text(encoding='utf-8'))} - {'worker_restore.py'}
    assert importers == {'worker_settle.py'}
