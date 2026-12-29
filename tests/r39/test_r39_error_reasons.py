import json
from pathlib import Path
import pytest

from amazonia.storage import Blocked, PreconditionFailed
from amazonia.tool_errors import public_error
from amazonia.egin_bridge import Capabilities, rpc


def test_real_refusals_pass_through():
    messages = [
        'File changed; inspect it again before deleting',
        'Move requires one source file and a new destination',
        'Rollback conflict. Undo later edits first',
        'Choose a committed change in this worktree',
        'Capability output too large; request a smaller scope'
    ]
    for m in messages:
        err = public_error(Blocked(m))
        assert err['code'] == 'OPERATION_BLOCKED'
        assert err['message'] == m
        assert err['retryable'] is False
    # Also test PreconditionFailed
    for m in messages:
        err = public_error(PreconditionFailed(m))
        assert err['code'] == 'OPERATION_BLOCKED'
        assert err['message'] == m


def test_blocked_hides_home():
    msg = 'Abandoned; worktree kept at ' + str(Path.home() / 'w')
    err = public_error(Blocked(msg))
    assert str(Path.home()) not in err['message']


def test_value_error_reason():
    err = public_error(ValueError('Provide 1 to 32 file changes'))
    assert err['code'] == 'INVALID_ARGUMENTS'
    assert err['message'] == 'Provide 1 to 32 file changes'
    assert err['retryable'] is True


def test_generic_cases():
    generic = 'Check required fields, types and bounds against the tool schema.'
    # ValueError with path
    err = public_error(ValueError('C:/Users/someone/secret'))
    assert err['message'] == generic
    # ValueError from int('hunter2')
    try:
        int('hunter2')
    except ValueError as e:
        err = public_error(e)
        assert err['message'] == generic
    # json.JSONDecodeError
    try:
        json.loads('secret doc')
    except json.JSONDecodeError as e:
        err = public_error(e)
        assert err['message'] == generic
    # TypeError
    err = public_error(TypeError('secret'))
    assert err['message'] == generic
    # KeyError
    err = public_error(KeyError('secret'))
    assert err['message'] == generic
    # Ensure 'secret' and 'hunter2' never appear in json.dumps of the result
    for exc in [ValueError('C:/Users/someone/secret'), TypeError('secret'), KeyError('secret')]:
        err = public_error(exc)
        assert 'secret' not in json.dumps(err)
    # hunter2 case
    try:
        int('hunter2')
    except ValueError as e:
        err = public_error(e)
        assert 'hunter2' not in json.dumps(err)


def test_tool_error_unchanged():
    from amazonia.tool_errors import ToolError
    err = public_error(ToolError('NO_PROGRESS', 'x y z'))
    assert err == {'code': 'NO_PROGRESS', 'message': 'x y z', 'retryable': False, 'suggested_tools': []}


def test_bridge_shows_reason_and_records_only_the_code():
    from amazonia.egin_bridge import Capabilities, rpc
    def remove(path: str = '') -> dict:
        """Docstring that raises Blocked('File changed; inspect it again before deleting');"""
        raise Blocked('File changed; inspect it again before deleting')
    caps = Capabilities([remove])
    seen = []
    caps.receipt = lambda name, args_digest: (lambda status, value: seen.append((status, value)))
    reply = rpc(caps, {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': 'remove', 'arguments': {}}})
    error = json.loads(reply['result']['content'][0]['text'])['error']
    assert error['message'] == 'File changed; inspect it again before deleting'
    assert seen == [('failed', 'OPERATION_BLOCKED')]


def test_only_placeholders_is_generic():
    from pathlib import Path
    from amazonia.storage import Blocked
    from amazonia.tool_errors import public_error
    exc = Blocked(str(Path.home() / 'c.txt'))
    details = public_error(exc)
    msg = details['message']
    assert msg == 'Inspect the task scope and prior receipts before continuing.'
    assert str(Path.home()) not in msg

def test_process_failure_hides_stderr():
    assert public_error(Blocked('python.exe failed (255): ssh: connect to host-1.example:22 refused'))['message'] == 'python.exe failed (255); its error output is not shown.'
