"""Hidden per-run snapshots of a worker worktree under refs/amazonia/<worktree>/r<n>.

Plumbing only: a temporary index, write-tree, commit-tree and update-ref;
HEAD, the branch and the real index never change, and nothing is pushed
(publish pushes only the branch).
"""
import os
import shutil
import tempfile
from pathlib import Path

from .process import checked
from .storage import Blocked
from .tool_errors import ToolError

PREFIX = 'refs/amazonia/'
MAX_FILE = 5_000_000
IDENTITY = {
    'GIT_AUTHOR_NAME': 'AMAZONIA',
    'GIT_COMMITTER_NAME': 'AMAZONIA',
    'GIT_AUTHOR_EMAIL': 'amazonia@localhost.invalid',
    'GIT_COMMITTER_EMAIL': 'amazonia@localhost.invalid',
}


def ref(work_id, run):
    """Return the ref name for a given worktree ID and run number."""
    return PREFIX + work_id + '/r' + str(int(run))


def _git(root, *args, env=None, data=None):
    """Run a git command in the given root with optional environment and data."""
    return checked(['git', '-C', str(root), *args], env=env, data=data, timeout=120).strip()


def take(root, work_id, run):
    """Take a snapshot of the worktree at the given root for work_id and run."""
    root = Path(root)
    real = Path(_git(root, 'rev-parse', '--path-format=absolute', '--git-path', 'index'))
    with tempfile.TemporaryDirectory() as scratch:
        index = Path(scratch) / 'index'
        if real.is_file():
            shutil.copyfile(real, index)
        env = {**os.environ, 'GIT_INDEX_FILE': str(index), 'GIT_LITERAL_PATHSPECS': '1', **IDENTITY}
        _git(root, 'add', '--update', env=env)
        untracked = _git(root, 'ls-files', '-z', '--others', '--exclude-standard', env=env)
        names = untracked.split(chr(0)) if untracked else []
        small = [
            name for name in names
            if (root / name).is_file() and (root / name).stat().st_size <= MAX_FILE
        ]
        if small:
            _git(
                root,
                'add',
                '--pathspec-from-file=-',
                '--pathspec-file-nul',
                env=env,
                data=chr(0).join(small),
            )
        tree = _git(root, 'write-tree', env=env)
        commit = _git(
            root,
            'commit-tree',
            tree,
            '-p',
            'HEAD',
            '-m',
            f'AMAZONIA run {run} snapshot',
            env=env,
        )
        _git(root, 'update-ref', ref(work_id, run), commit)
        return commit


def take_quietly(root, work_id, run):
    """Take a snapshot but return None on expected errors."""
    try:
        return take(root, work_id, run)
    except (Blocked, OSError, ValueError):
        return None


def runs(root, work_id):
    """Return a sorted list of run numbers for which snapshots exist."""
    try:
        output = _git(
            root,
            'for-each-ref',
            '--format=%(refname)',
            PREFIX + work_id + '/',
        )
    except (Blocked, OSError):
        return []
    runs = []
    for line in output.splitlines():
        if line.endswith('/'):
            continue
        # Expect format: refs/amazonia/<work_id>/r<number>
        if not line.startswith(PREFIX + work_id + '/r'):
            continue
        suffix = line[len(PREFIX + work_id + '/r'):]
        if suffix.isdigit():
            runs.append(int(suffix))
    return sorted(runs)


def restore(root, work_id, run, path):
    """Restore a single file from the snapshot for work_id and run."""
    if int(run) not in runs(root, work_id):
        raise ToolError('OPERATION_BLOCKED', f'No snapshot r{run} for this worktree')
    _git(
        root,
        'restore',
        f'--source={ref(work_id, run)}',
        '--worktree',
        '--',
        path,
        env={**os.environ, 'GIT_LITERAL_PATHSPECS': '1'},
    )
