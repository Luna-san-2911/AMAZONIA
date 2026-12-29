'''Facts about code_task runs read from proposals, worker records and Git, never the model's words.

worktree_changes gives what a failed or interrupted run left in its worktree;
turn_lines is the trusted terminal block printed after a chat reply for the code_tasks
of the current user turn (rendering only, never model input).
No user text is read or stored.
'''
from pathlib import Path

UNSETTLED = frozenset({'failed', 'needs_reconciliation', 'executing'})


def worktree_changes(store, rec):
    """Return dict of changes for a code_task record if it is unsettled and has worker run and worktree; else None."""
    if not (isinstance(rec, dict) and rec.get('action') == 'code_task' and rec.get('status') in UNSETTLED):
        return None
    try:
        from .resume_rules import code_work_id
        work_id = code_work_id(rec['parameters'])
    except (KeyError, TypeError):
        return None
    record = store.get('worker_runs', work_id)
    tree = store.get('worktrees', work_id)
    if not (isinstance(record, dict) and isinstance(tree, dict)):
        return None
    if record.get('proposal') != rec.get('id'):
        return None
    if not isinstance(tree.get('path'), str):
        return None
    from . import change_summary, worktree_snapshots
    out = change_summary.report(store, tree, record)
    out['snapshot_runs'] = worktree_snapshots.runs(Path(tree['path']), work_id)
    return out


def _since(store, session):
    """When the current user turn began, or None (user_turn keeps the record)."""
    from .user_turn import turn_started
    return turn_started(store, session)


def _touched(rec):
    """Return the latest timestamp among created_at, started_at, completed_at, failed_at, or 0 if none."""
    candidates = []
    for k in ('created_at', 'started_at', 'completed_at', 'failed_at'):
        v = rec.get(k)
        if isinstance(v, (int, float)):
            candidates.append(v)
    return max(candidates) if candidates else 0


def _file_line(row):
    """Format a single file change line for display."""
    from .banner_text import clean
    path = row.get('path')
    counts = ''
    added = row.get('added')
    removed = row.get('removed')
    if isinstance(added, int) and isinstance(removed, int):
        counts = f'+{added} -{removed}'
    else:
        lines = row.get('lines')
        counts = str(lines) if lines is not None else ''
    parse = ''
    if row.get('syntax_error'):
        parse = row['syntax_error']
    elif isinstance(path, str) and path.endswith('.py'):
        parse = 'parses'
    parts = [str(path) if path is not None else '', str(row.get('status', '')), counts, parse]
    # Filter out empty strings
    parts = [p for p in parts if p != '']
    return '  ' + '  '.join(clean(part, 120) for part in parts)


def turn_lines(store, session):
    """Return lines of receipts for code_tasks in the current user turn."""
    from .banner_text import clean
    since = _since(store, session)
    if since is None:
        return []
    # Gather proposals that are code_task, same session, and touched since the turn start
    rows = []
    for rec in store.items('proposals'):
        if isinstance(rec, dict) and rec.get('action') == 'code_task' and rec.get('session') == session:
            if _touched(rec) >= since:
                rows.append(rec)
    if not rows:
        return []
    rows.sort(key=_touched)
    lines = ['Receipts this turn (from Git and the run records, not from the reply):']
    for rec in rows:
        task = (rec.get('parameters') or {}).get('task_id', '')
        lines.append(clean(f'code_task {rec.get("id")} ({task}): {rec.get("status")}', 160))
        result = rec.get('result') if rec.get('status') == 'completed' else worktree_changes(store, rec)
        if not isinstance(result, dict):
            lines.append('  no worker record: nothing is known to have changed')
            continue
        changes = result.get('changes') if isinstance(result.get('changes'), dict) else {}
        files = [row for row in changes.get('files') or [] if isinstance(row, dict)]
        if not files:
            lines.append('  files changed: none')
        for row in files:
            lines.append(_file_line(row))
        total = changes.get('files_total')
        if type(total) is int and total > len(files):
            lines.append(f'  ... {total - len(files)} more files')
        receipt = result.get('preflight')
        if isinstance(receipt, dict):
            lines.append('  tests run: ' + ('passed' if receipt.get('passed') else 'failed'))
        else:
            lines.append('  tests run: none')
    return lines
