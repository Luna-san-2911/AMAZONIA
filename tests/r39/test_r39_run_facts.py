from amazonia.run_facts import turn_lines

class FakeStore:
    def __init__(self, rows):
        self._data = {}
        for collection, mapping in rows.items():
            self._data[collection] = dict(mapping)

    def get(self, collection, key, default=None):
        return self._data.get(collection, {}).get(key, default)

    def items(self, collection):
        return list(self._data.get(collection, {}).values())


def test_turn_lines_lists_this_turns_code_tasks():
    store = FakeStore({
        'user_turns': {'s': {'at': 100}},
        'proposals': {
            'p1': {
                'id': 'p1',
                'action': 'code_task',
                'session': 's',
                'status': 'completed',
                'parameters': {'task_id': 'fix'},
                'completed_at': 150,
                'result': {
                    'changes': {
                        'files': [
                            {'path': 'a.py', 'status': 'modified', 'added': 3, 'removed': 1},
                            {'path': 'b.py', 'status': 'added', 'added': 2, 'removed': 0, 'syntax_error': 'does not parse: line 2'}
                        ],
                        'files_total': 2
                    },
                    'preflight': {'passed': True}
                }
            },
            'p2': {
                'id': 'p2',
                'action': 'code_task',
                'session': 's',
                'status': 'completed',
                'parameters': {'task_id': 'old'},
                'completed_at': 50,
                'result': {}
            },
            'p3': {
                'id': 'p3',
                'action': 'code_task',
                'session': 'other',
                'status': 'completed',
                'parameters': {'task_id': 'other'},
                'completed_at': 200,
                'result': {}
            }
        }
    })
    assert turn_lines(store, 's') == [
        'Receipts this turn (from Git and the run records, not from the reply):',
        'code_task p1 (fix): completed',
        '  a.py  modified  +3 -1  parses',
        '  b.py  added  +2 -0  does not parse: line 2',
        '  tests run: passed'
    ]


def test_no_turn_record_or_no_code_task_prints_nothing():
    store = FakeStore({})
    assert turn_lines(store, 's') == []
    store = FakeStore({'user_turns': {'s': {'at': 100}}})
    assert turn_lines(store, 's') == []


def test_failed_without_worker_record():
    store = FakeStore({
        'user_turns': {'s': {'at': 100}},
        'proposals': {
            'p1': {
                'id': 'p1',
                'action': 'code_task',
                'session': 's',
                'status': 'failed',
                'parameters': {'project': 'repo', 'task_id': 'fix'},
                'failed_at': 150
            }
        }
    })
    assert turn_lines(store, 's') == [
        'Receipts this turn (from Git and the run records, not from the reply):',
        'code_task p1 (fix): failed',
        '  no worker record: nothing is known to have changed'
    ]


def test_worktree_changes_needs_the_run_of_this_proposal():
    store = FakeStore({
        'user_turns': {'s': {'at': 100}},
        'proposals': {
            'p1': {
                'id': 'p1',
                'action': 'code_task',
                'session': 's',
                'parameters': {'project': 'repo'},
                'failed_at': 150
            }
        },
        'worker_runs': {
            'w1': {
                'proposal': 'p2',  # different proposal
                'work_id': 'w1'
            }
        },
        'worktrees': {
            'w1': {'path': '/tmp/worktree'}
        }
    })
    from amazonia.run_facts import worktree_changes
    rec = store.get('proposals', 'p1')
    assert worktree_changes(store, rec) is None
    # a completed rec gives None
    store._data['proposals']['p1']['status'] = 'completed'
    store._data['proposals']['p1']['result'] = {}
    assert worktree_changes(store, store.get('proposals', 'p1')) is None
