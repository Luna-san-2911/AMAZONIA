"""Worker source reads reach the model unescaped, and Python writes are syntax checked, never run."""
import json

import pytest

from amazonia.egin_bridge import Capabilities, rpc
from amazonia.workspace_tools import worker_tools

SOURCE = 'import json\n\n\ndef line():\n    return json.dumps({"a": "b\\n"}) + \'\\n\'\n'
BROKEN = 'def f():\n    return {"a": 1)\n'


@pytest.fixture(params=[True, False], ids=["journal", "plain"])
def worker(tmp_path, request):
    root = tmp_path / "work"
    root.mkdir()
    journal = tmp_path / "journal" if request.param else None
    return root, Capabilities(worker_tools(root, True, journal=journal))


def reply(capabilities, name, **arguments):
    """The exact text Egin puts in the model's tool message."""
    result = rpc(capabilities, {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                "params": {"name": name, "arguments": arguments}})["result"]
    assert not result["isError"], result
    [block] = result["content"]
    return block["text"]


def test_read_code_text_is_the_file_itself(worker):
    root, capabilities = worker
    (root / "a.py").write_bytes(SOURCE.encode())
    assert reply(capabilities, "read_code", path="a.py") == SOURCE


def test_read_code_range_text_follows_a_metadata_line(worker):
    root, capabilities = worker
    (root / "a.py").write_bytes(SOURCE.encode())
    header, _, text = reply(capabilities, "read_code_range", path="a.py", start_line=4, limit=1).partition("\n")
    assert text == "def line():\n"
    meta = json.loads(header)
    assert set(meta) == {"path", "start_line", "next_line", "sha256"}
    assert (meta["path"], meta["start_line"], meta["next_line"]) == ("a.py", 4, 5)


def test_text_read_back_is_a_valid_edit_target(worker):
    root, capabilities = worker
    (root / "a.py").write_bytes(SOURCE.encode())
    text = reply(capabilities, "read_code_range", path="a.py", start_line=5, limit=1).partition("\n")[2]
    reply(capabilities, "edit_code", path="a.py", old=text, new="    return 1\n")
    assert (root / "a.py").read_text().endswith("    return 1\n")


def test_empty_file_read_is_not_an_empty_message(worker):
    root, capabilities = worker
    (root / "empty.py").write_bytes(b"")
    assert reply(capabilities, "read_code", path="empty.py") == "(empty file)"


def test_broken_python_write_and_edit_report_line_and_message(worker):
    root, capabilities = worker
    written = reply(capabilities, "write_code", path="a.py", content=BROKEN)
    assert "SyntaxError" in written and "line 2" in written and "does not match" in written
    assert (root / "a.py").read_text() == BROKEN
    reply(capabilities, "write_code", path="b.py", content="x = 1\ny = 2\n")
    edited = reply(capabilities, "edit_code", path="b.py", old="y = 2", new="return y")
    assert "SyntaxError" in edited and "line 2" in edited and "outside function" in edited
    assert (root / "b.py").read_text() == "x = 1\nreturn y\n"


@pytest.mark.parametrize(("name", "content", "old"), [
    ("a.py", "x = 1\n", "1"), ("a.py", "\ufeffx = 1\r\ny = '\\d'\r\n", "x"), ("notes.txt", BROKEN, "def")])
def test_valid_python_and_other_files_report_nothing(worker, name, content, old):
    _, capabilities = worker
    assert "SyntaxError" not in reply(capabilities, "write_code", path=name, content=content)
    assert "SyntaxError" not in reply(capabilities, "edit_code", path=name, old=old, new=old + "2")


def test_syntax_check_never_runs_the_code(worker, tmp_path):
    _, capabilities = worker
    sentinel = tmp_path / "executed"
    code = f"open({str(sentinel)!r}, 'w').close()\nraise SystemExit(3)\n"
    reply(capabilities, "write_code", path="a.py", content=code)
    reply(capabilities, "edit_code", path="a.py", old="SystemExit(3)", new="SystemExit(4)")
    assert not sentinel.exists()
