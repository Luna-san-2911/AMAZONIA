"""Terminal-only `amazonia code-task restore <proposal-or-worktree> --run N --path <file>`.

Puts one file of a hidden run snapshot (worktree_snapshots) back into a worker worktree.

The owner types y; the worker locks are held; HEAD, the branch and the index do not change.
Only worker_settle imports this module: no tool, action, capability or chat command reaches it.
"""
from __future__ import annotations

import sys
from pathlib import Path

from .storage import Blocked, Store, digest, ident


def worktree(store, key):
    """Return the worktree record for a proposal or worktree key."""
    if key.startswith('w-'):
        rec = store.get('worktrees', ident(key))
    else:
        rec = store.get('proposals', ident(key))
        if not rec or rec.get('action') != 'code_task':
            raise Blocked('Unknown proposal or worktree')
        from .resume_rules import code_work_id
        rec = store.get('worktrees', code_work_id(rec['parameters']))
    if not rec or not Path(rec['path']).is_dir():
        raise Blocked('The worktree is unavailable')
    return rec


def restore(store, key, run, path):
    """Restore one file from a run snapshot into the worktree."""
    from .git_worktrees import work_lock
    from .workspace_paths import workspace_path
    from . import worktree_snapshots

    tree = worktree(store, key)
    root = Path(tree['path'])
    project = ident(tree['project'])
    worktree_id = tree['id']

    with work_lock(store, 'project-owner-' + digest(project)[:24]):
        with work_lock(store, 'worktree-' + digest(worktree_id)[:24]):
            workspace_path(root, path)
            worktree_snapshots.restore(root, worktree_id, run, path)

    return {'worktree': tree['id'], 'path': path, 'run': int(run)}


def cli(args) -> int:
    """Terminal interface for restore."""
    store = Store(args.state)
    if not (sys.stdin and sys.stdin.isatty()):
        raise Blocked('amazonia code-task restore needs an interactive terminal')
    if args.run is None or not args.path:
        raise Blocked('Give --run N and --path <file>')
    tree = worktree(store, args.proposal)
    from . import worktree_snapshots
    root = Path(tree['path'])
    worktree_id = tree['id']
    snapshots = worktree_snapshots.runs(root, worktree_id)
    print('Worktree: ' + tree['path'])
    print('Snapshots: ' + (', '.join('r' + str(n) for n in snapshots) or 'none'))
    try:
        question = f'Overwrite {args.path} in the worktree with its copy from run {args.run}? [y/N] '
        answer = input(question).strip().lower()
    except (EOFError, KeyboardInterrupt):
        answer = ''
    if answer not in {'y', 'yes'}:
        raise Blocked('Nothing restored')
    view = restore(store, args.proposal, args.run, args.path)
    print('Restored ' + view['path'] + ' from run ' + str(view['run']))
    return 0
