"""Plain text for the model of worker search and git results.

The tools still return their dicts (receipts, replay records and change summaries keep
reading them); only the text Egin shows the model is rendered here. JSON-encoded source
lines carry \\n and \\" escapes that a model copies into the files it edits.
"""


def search_text(result):
    """`path:line: text` per hit, then one footer line: end of results or the cursor to continue."""
    lines = [f"{hit['path']}:{hit['line']}: {hit['text']}" for hit in result["matches"]]
    skipped = f"; skipped={result['skipped']}" if result["skipped"] else ""
    if result["next_file"] is None:
        return "\n".join(lines or ["No matches."]) + "\n-- end of results" + skipped
    cursor = f"-- more results: next_file={result['next_file']} next_after_line={result['next_after_line']}"
    return "\n".join(lines or ["No matches on this page."]) + f"\n{cursor}; pass them as file_offset and after_line{skipped}"


def git_text(result):
    """The raw git text, then a continuation line when the output was cut."""
    text = result["text"] or "(empty output)"
    if result["next_offset"] is None:
        return text
    return text + f"\n-- output continues: call inspect_git again with offset={result['next_offset']}"
