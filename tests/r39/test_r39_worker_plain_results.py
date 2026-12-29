"""Worker search and git results reach the model as plain text; argument errors name the field."""
import json
import re
import subprocess

import pytest

from amazonia import line_endings
from amazonia.egin_bridge import Capabilities, rpc
from amazonia.tool_errors import public_error
from amazonia.workspace_tools import MAX_TOOL_TEXT, worker_tools
from r39.test_r39_worker_source_results import reply, worker  # noqa: F401 - fixture

TRICKY = 'return json.dumps({"a": "b\\n"}) + \'\\n\'  # tab\\t \\u00e9 \u00e9'


def fail(capabilities, name, **arguments):
    """The error the model sees for a rejected call."""
    result = rpc(capabilities, {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                "params": {"name": name, "arguments": arguments}})["result"]
    assert result["isError"], result
    return json.loads(result["content"][0]["text"])["error"]


def footer(text):
    body, _, last = text.rstrip("\n").rpartition("\n")
    return body, last


# --- search_code -----------------------------------------------------------------------------

def test_search_hit_with_quotes_and_backslashes_comes_back_verbatim(worker):
    root, capabilities = worker
    (root / "a.py").write_text("x = 1\n    " + TRICKY + "\n", encoding="utf-8")
    text = reply(capabilities, "search_code", query="json.dumps")
    assert "a.py:2:     " + TRICKY + "\n" in text
    assert not text.lstrip().startswith("{") and '"matches"' not in text and "\\\\n" not in text


def test_search_footer_says_end_or_how_to_continue(worker):
    root, capabilities = worker
    (root / "a.py").write_text("hit\nhit\n", encoding="utf-8")
    done = reply(capabilities, "search_code", query="hit")
    assert done.splitlines() == ["a.py:1: hit", "a.py:2: hit", "-- end of results"]
    more = reply(capabilities, "search_code", query="hit", limit=1)
    body, last = footer(more)
    assert body == "a.py:1: hit"
    assert last == "-- more results: next_file=0 next_after_line=1; pass them as file_offset and after_line"
    assert reply(capabilities, "search_code", query="absent").splitlines() == ["No matches.", "-- end of results"]


def test_search_pagination_follows_the_plain_footer(worker):
    root, capabilities = worker
    for name in ("a.py", "b.py", "c.py"):
        (root / name).write_text("hit one\nmiss\nhit two\n", encoding="utf-8")
    seen, arguments = [], {"query": "hit", "limit": 2}
    for _ in range(10):
        body, last = footer(reply(capabilities, "search_code", **arguments))
        seen += [line for line in body.splitlines() if line != "No matches."]
        cursor = re.fullmatch(r"-- more results: next_file=(\d+) next_after_line=(\d+);.*", last)
        if not cursor:
            assert last.startswith("-- end of results")
            break
        arguments = {"query": "hit", "limit": 2, "file_offset": int(cursor[1]), "after_line": int(cursor[2])}
    assert seen == [f"{n}.py:{line}: hit {word}" for n in "abc" for line, word in ((1, "one"), (3, "two"))]


def test_search_output_bound_still_paginates_and_reports_skipped_files(worker):
    root, capabilities = worker
    (root / "a.py").write_text("".join(f"{'x' * 100} hit{i} {'y' * 300}\n" for i in range(60)), encoding="utf-8")
    (root / "bin.dat").write_bytes(b"\0hit")
    body, last = footer(reply(capabilities, "search_code", query="hit", limit=30))
    shown = body.count("\n") + 1
    assert 0 < shown < 30 and len(body.encode()) <= MAX_TOOL_TEXT
    assert last == f"-- more results: next_file=0 next_after_line={shown}; pass them as file_offset and after_line"
    rest = reply(capabilities, "search_code", query="hit", file_offset=0, after_line=shown, limit=30)
    assert rest.startswith(f"a.py:{shown + 1}: ")
    dict_result = capabilities.invoke("search_code", {"query": "hit", "limit": 30})
    assert isinstance(dict_result, dict) and dict_result["next_after_line"] == shown
    assert reply(capabilities, "search_code", query="hit", file_offset=1).splitlines() == [
        "No matches.", "-- end of results; skipped=1"]


def test_search_hit_text_cannot_pose_as_the_footer(worker):
    root, capabilities = worker
    (root / "a.py").write_text("-- end of results\n", encoding="utf-8")
    assert reply(capabilities, "search_code", query="end").splitlines() == [
        "a.py:1: -- end of results", "-- end of results"]


# --- inspect_git -----------------------------------------------------------------------------

@pytest.fixture
def repo(tmp_path):
    def git(*args):
        subprocess.run(["git", "-C", str(tmp_path / "work"), *args], check=True, capture_output=True)

    root = tmp_path / "work"
    root.mkdir()
    git("init")
    (root / "a.py").write_text("value = 1\n", encoding="utf-8")
    git("add", "--force", "--", "a.py")
    git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-m", 'say "hi" \\ now')
    return root, Capabilities(worker_tools(root, False))


def test_git_diff_text_is_verbatim_plain_text(repo):
    root, capabilities = repo
    (root / "a.py").write_text("value = " + '"q\\n"' + "\n", encoding="utf-8")
    text = reply(capabilities, "inspect_git", operation="diff", path="a.py")
    assert text == capabilities.invoke("inspect_git", {"operation": "diff", "path": "a.py"})["text"]
    assert '+value = "q\\n"\n' in text and "-value = 1\n" in text and not text.startswith("{")


def test_git_history_and_status_are_raw_git_text(repo):
    root, capabilities = repo
    assert reply(capabilities, "inspect_git", operation="history").endswith(' say "hi" \\ now\n')
    (root / "new.py").write_text("x\n", encoding="utf-8")
    assert reply(capabilities, "inspect_git", operation="status") == "?? new.py\n"
    (root / "new.py").unlink()
    assert reply(capabilities, "inspect_git", operation="status") == "(empty output)"


def test_git_continuation_line_and_offset_reassemble_the_diff(repo):
    root, capabilities = repo
    body = "".join(f'line {i} "q" \\\\ {i}\n' for i in range(400))
    (root / "a.py").write_text(body, encoding="utf-8")
    first = capabilities.invoke("inspect_git", {"operation": "diff", "path": "a.py"})
    assert first["next_offset"] == len(first["text"])
    parts, offset = [], 0
    for _ in range(20):
        text = reply(capabilities, "inspect_git", operation="diff", path="a.py", offset=offset)
        marker = re.search(r"\n-- output continues: call inspect_git again with offset=(\d+)\n?$", text)
        parts.append(text[:marker.start()] if marker else text)
        if not marker:
            break
        offset = int(marker[1])
    joined = "".join(parts)
    assert len(parts) > 1 and parts[0] == first["text"] and joined.startswith("diff --git a/a.py b/a.py\n")
    assert [line for line in joined.splitlines() if line.startswith("+line ")] == [
        f'+line {i} "q" \\\\ {i}' for i in range(400)]
    assert "continues" not in parts[-1]


# --- argument errors name the field --------------------------------------------------------------

def test_read_code_range_limit_error_names_field_and_bound(worker):
    root, capabilities = worker
    (root / "a.py").write_text("x\n", encoding="utf-8")
    error = fail(capabilities, "read_code_range", path="a.py", limit=300)
    assert error["code"] == "INVALID_ARGUMENTS" and error["field"] == "limit" and error["retryable"] is True
    assert error["message"] == "Parameter limit of read_code_range must be at most 200 (got 300)."
    assert fail(capabilities, "read_code_range", path="a.py", limit=0)["message"] == (
        "Parameter limit of read_code_range must be at least 1 (got 0).")
    low = fail(capabilities, "read_code_range", path="a.py", start_line=0)
    assert low["field"] == "start_line" and low["message"] == (
        "Parameter start_line of read_code_range must be at least 1 (got 0).")


@pytest.mark.parametrize(("tool", "arguments", "field", "message"), [
    ("list_code_page", {"limit": 101}, "limit", "Parameter limit of list_code_page must be at most 100 (got 101)."),
    ("list_code_page", {"offset": -1}, "offset", "Parameter offset of list_code_page must be at least 0 (got -1)."),
    ("search_code", {"query": "x", "limit": 31}, "limit", "Parameter limit of search_code must be at most 30 (got 31)."),
    ("search_code", {"query": "x", "file_offset": -2}, "file_offset",
     "Parameter file_offset of search_code must be at least 0 (got -2)."),
    ("search_code", {"query": "x", "after_line": -1}, "after_line",
     "Parameter after_line of search_code must be at least 0 (got -1)."),
    ("search_code", {"query": "x" * 251}, "query",
     "Parameter query of search_code must be 1 to 250 characters (got 251)."),
    ("search_code", {"query": ""}, "query", "Parameter query of search_code must be 1 to 250 characters (got 0)."),
    ("search_code", {"query": "a\nb"}, "query",
     "Parameter query of search_code must be one literal line without line breaks or NUL characters."),
    ("inspect_git", {"operation": "status", "offset": -5}, "offset",
     "Parameter offset of inspect_git must be at least 0 (got -5)."),
    ("inspect_git", {"operation": "diff"}, "path",
     "Parameter path of inspect_git must name one relative file for operation diff."),
])
def test_page_and_search_bounds_name_the_field(worker, tool, arguments, field, message):
    _, capabilities = worker
    error = fail(capabilities, tool, **arguments)
    assert (error["code"], error["field"], error["message"]) == ("INVALID_ARGUMENTS", field, message)


def test_unknown_parameter_names_it_and_the_allowed_ones(worker):
    _, capabilities = worker
    error = fail(capabilities, "search_code", query="x", path="a.py")
    assert error["code"] == "INVALID_ARGUMENTS" and error["field"] == "path"
    assert error["message"] == ("Unknown parameter path for search_code; "
                                "allowed: query, scope, file_offset, after_line, limit.")
    assert error["allowed"] == ["query", "scope", "file_offset", "after_line", "limit"]


def test_unknown_parameter_never_echoes_a_long_or_odd_key(worker):
    _, capabilities = worker
    error = fail(capabilities, "search_code", query="x", **{"C:/secret/" + "k" * 40: 1})
    assert error["field"] == "arguments" and "secret" not in json.dumps(error)
    assert error["message"] == "Unknown parameter for search_code; allowed: query, scope, file_offset, after_line, limit."


def test_an_uncurated_value_error_still_collapses_to_the_generic_text():
    error = public_error(ValueError("C:/Users/someone/secret"))
    assert error["message"] == "Check required fields, types and bounds against the tool schema."
    assert "secret" not in json.dumps(error)


# --- line endings ----------------------------------------------------------------------------------

def test_replace_excerpt_docstring_names_the_matched_spans_endings():
    doc = " ".join(line_endings.replace_excerpt.__doc__.split())
    assert "MATCHED SPAN" in doc and "dominant" in doc and "takes its endings, or else the file's" not in doc


def test_ambiguous_edit_in_a_mixed_file_tells_the_worker_to_widen_the_excerpt(worker):
    root, capabilities = worker
    (root / "m.txt").write_bytes(b"a\r\nb\r\nc\r\na\nb\nd\n")
    error = fail(capabilities, "edit_code", path="m.txt", old="a\nb", new="z")
    assert error["code"] == "EDIT_TARGET_AMBIGUOUS" and error["matches"] == 2 and error["retryable"] is True
    message = error["message"]
    assert "2 places" in message and "surrounding lines" in message and "exactly once" in message
    assert "mixes CRLF and LF" in message
    assert (root / "m.txt").read_bytes() == b"a\r\nb\r\nc\r\na\nb\nd\n"
    reply(capabilities, "edit_code", path="m.txt", old="a\nb\nc", new="z")
    assert (root / "m.txt").read_bytes() == b"z\r\na\nb\nd\n"


def test_ambiguous_edit_in_a_uniform_file_widens_without_the_mixed_note(worker):
    root, capabilities = worker
    (root / "m.txt").write_bytes(b"a\nb\na\nb\n")
    message = fail(capabilities, "edit_code", path="m.txt", old="a", new="z")["message"]
    assert "2 places" in message and "surrounding lines" in message and "mixes" not in message


def test_missing_edit_target_keeps_its_message(worker):
    root, capabilities = worker
    (root / "m.txt").write_bytes(b"a\n")
    error = fail(capabilities, "edit_code", path="m.txt", old="zzz", new="z")
    assert error["code"] == "EDIT_TARGET_MISSING" and error["message"].startswith("Edit target must match exactly once")
