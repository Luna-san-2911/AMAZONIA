"""Test edit_guard integration with worker tools."""

import json

from amazonia.egin_bridge import rpc
from r39.test_r39_worker_source_results import reply, worker  # noqa: F401 - fixture


def fail(capabilities, name, **arguments):
    result = rpc(capabilities, {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                "params": {"name": name, "arguments": arguments}})["result"]
    assert result["isError"], result
    [block] = result["content"]
    return json.loads(block["text"])["error"]


def test_edit_that_breaks_python_is_not_saved(worker):
    root, capabilities = worker
    (root / "m.py").write_bytes(b"def f():\n    return 1")
    error = fail(capabilities, "edit_code", path="m.py", old="return 1", new="return (")
    assert error["code"] == "INVALID_PATCH_SYNTAX"
    assert (root / "m.py").read_bytes() == b"def f():\n    return 1"


def test_new_file_that_does_not_parse_is_not_saved(worker):
    root, capabilities = worker
    error = fail(capabilities, "write_code", path="new.py", content="def f(:")
    assert error["code"] == "INVALID_PATCH_SYNTAX"
    assert not (root / "new.py").exists()


def test_already_broken_file_can_still_be_edited(worker):
    root, capabilities = worker
    (root / "m.py").write_bytes(b"x = (")
    edited = reply(capabilities, "edit_code", path="m.py", old="x = (", new="y = (")
    assert "Saved" in edited
    assert "cannot parse" in edited.lower()
    assert (root / "m.py").read_bytes() == b"y = ("


def test_escaped_newlines_are_refused(worker):
    root, capabilities = worker
    (root / "m.py").write_bytes(b"x = 1")
    content = "x = 1" + chr(92) + "n" + "y = 2"
    error = fail(capabilities, "write_code", path="m.py", content=content)
    assert error["code"] == "INVALID_PATCH_SYNTAX"
    assert (root / "m.py").read_bytes() == b"x = 1"


def test_whole_file_write_removing_definitions_needs_a_repeat(worker):
    root, capabilities = worker
    original = b"def f():\n    pass\ndef g():\n    pass"
    (root / "m.py").write_bytes(original)
    content = "def f():\n    pass"
    error = fail(capabilities, "write_code", path="m.py", content=content)
    assert error["code"] == "OPERATION_BLOCKED"
    assert error["removed"] == ["g"]
    assert (root / "m.py").read_bytes() == original
    reply(capabilities, "write_code", path="m.py", content=content)
    assert (root / "m.py").read_bytes() == content.encode()


def test_invalid_json_is_not_saved(worker):
    root, capabilities = worker
    (root / "d.json").write_bytes(b"{}")
    error = fail(capabilities, "edit_code", path="d.json", old="{", new="{bad")
    assert error["code"] == "INVALID_PATCH_SYNTAX"
    assert (root / "d.json").read_bytes() == b"{}"


def test_move_to_python_name_checks_syntax(worker):
    root, capabilities = worker
    (root / "notes.txt").write_bytes(b"x = (")
    error = fail(capabilities, "move_code", path="notes.txt", destination="x.py")
    assert error["code"] == "INVALID_PATCH_SYNTAX"
    assert (root / "notes.txt").read_bytes() == b"x = ("
    assert not (root / "x.py").exists()


def call(capabilities, name, **arguments):
    return rpc(capabilities, {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call',
                               'params': {'name': name, 'arguments': arguments}})['result']['content'][0]['text']


def test_binary_file_move_is_not_syntax_checked(worker):
    root, capabilities = worker
    (root / 'b.bin').write_bytes(bytes([0, 1]))
    text = call(capabilities, 'move_code', path='b.bin', destination='c.bin')
    assert 'INVALID_PATCH_SYNTAX' not in text


def test_non_utf8_overwrite_is_not_an_argument_error(worker):
    root, capabilities = worker
    (root / 'x.txt').write_bytes(bytes([255]))
    text = call(capabilities, 'write_code', path='x.txt', content='ok')
    # The journal path refused undecodable files before this change; only the guard is checked here.
    assert 'INVALID_PATCH_SYNTAX' not in text and 'OPERATION_BLOCKED' not in text
