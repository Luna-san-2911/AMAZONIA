"""F3.4 review: CRLF worktrees (git core.autocrlf on Windows) read and edit consistently.

The model sees LF text; an edit keeps the file's own line endings byte for byte.
"""
from hashlib import sha256
import json

import pytest

from amazonia.egin_bridge import Capabilities
from amazonia.workspace_tools import worker_tools
from r39.test_r39_worker_source_results import refusal, reply, worker  # noqa: F401 - fixture

CRLF = b"def f():\r\n    return 1\r\n\r\n\r\ndef g():\r\n    return 2\r\n"


def read(capabilities, path):
    return reply(capabilities, "read_code", path=path)


def test_multi_line_edit_of_text_read_back_keeps_crlf(worker):
    root, capabilities = worker
    (root / "m.py").write_bytes(CRLF)
    assert "\r" not in read(capabilities, "m.py")
    edited = reply(capabilities, "edit_code", path="m.py", old="def f():\n    return 1",
                   new="def f():\n    x = 3\n    return x")
    assert "SyntaxError" not in edited
    assert (root / "m.py").read_bytes() == CRLF.replace(b"    return 1", b"    x = 3\r\n    return x")


def test_single_line_edit_adding_lines_uses_crlf(worker):
    root, capabilities = worker
    (root / "m.py").write_bytes(CRLF)
    reply(capabilities, "edit_code", path="m.py", old="return 2", new="y = 2\n    return y")
    assert (root / "m.py").read_bytes() == CRLF.replace(b"return 2", b"y = 2\r\n    return y")


def test_read_code_range_text_edits_and_its_digest_is_the_file(worker):
    root, capabilities = worker
    (root / "m.py").write_bytes(CRLF)
    header, _, text = reply(capabilities, "read_code_range", path="m.py", start_line=5, limit=2).partition("\n")
    assert text == "def g():\n    return 2\n"
    assert json.loads(header)["sha256"] == sha256(CRLF).hexdigest()
    reply(capabilities, "edit_code", path="m.py", old=text, new="def g():\n    return 4\n")
    assert (root / "m.py").read_bytes() == CRLF.replace(b"return 2", b"return 4")
    header = reply(capabilities, "read_code_range", path="m.py").partition("\n")[0]
    reply(capabilities, "remove_code", path="m.py", sha256=json.loads(header)["sha256"])
    assert not (root / "m.py").exists()


def test_mixed_endings_only_change_the_edited_lines(worker):
    root, capabilities = worker
    (root / "m.txt").write_bytes(b"a\r\nb\r\nc\nd\ne\r\n")
    reply(capabilities, "edit_code", path="m.txt", old="c\nd", new="C\nD")
    assert (root / "m.txt").read_bytes() == b"a\r\nb\r\nC\nD\ne\r\n"


def test_uniqueness_is_checked_on_the_normalised_text(worker):
    root, capabilities = worker
    (root / "m.txt").write_bytes(b"a\r\nb\r\na\nb\n")
    with pytest.raises(AssertionError, match="EDIT_TARGET_AMBIGUOUS"):
        reply(capabilities, "edit_code", path="m.txt", old="a\nb", new="z")


def test_crlf_syntax_check(worker):
    root, capabilities = worker
    (root / "m.py").write_bytes(CRLF)
    error = refusal(capabilities, "edit_code", path="m.py", old="    return 2", new="return 2")
    assert error["code"] == "INVALID_PATCH_SYNTAX" and error["line"] == 6
    assert (root / "m.py").read_bytes() == CRLF


def test_write_code_keeps_an_existing_files_crlf(worker):
    root, capabilities = worker
    (root / "m.py").write_bytes(CRLF)
    reply(capabilities, "write_code", path="m.py", content="def f():\n    return 1\n\n\ndef g():\n    return 3\n")
    assert (root / "m.py").read_bytes() == CRLF.replace(b"return 2", b"return 3")
    reply(capabilities, "write_code", path="new.py", content="x = 1\n")
    assert (root / "new.py").read_bytes() == b"x = 1\n"


def test_apply_patch_keeps_crlf_and_its_digests_match(tmp_path):
    root = tmp_path / "work"
    root.mkdir()
    (root / "m.py").write_bytes(CRLF)
    tools = Capabilities(worker_tools(root, True, journal=tmp_path / "journal"))
    digest = tools.invoke("read_code_range", {"path": "m.py"})["sha256"]
    change = tools.invoke("apply_patch", {"changes": [{"path": "m.py", "sha256": digest, "content": "x = 1\n"}]})
    assert (root / "m.py").read_bytes() == b"x = 1\r\n"
    assert change["files"]["m.py"] == sha256(b"x = 1\r\n").hexdigest()
    tools.invoke("rollback_change", {"change": change["change"]})
    assert (root / "m.py").read_bytes() == CRLF
