"""Line endings of worktree text: the model reads and edits LF, a file keeps its own.

Git on Windows (core.autocrlf) checks worktrees out as CRLF.
"""
from bisect import bisect_left
import re


def lf(text):
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _dominant(*texts):
    """The most common ending of the first text that has one; LF for none."""
    for text in texts:
        crlf = text.count("\r\n")
        counts = {"\n": text.count("\n") - crlf, "\r\n": crlf, "\r": text.count("\r") - crlf}
        if any(counts.values()):
            return max(counts, key=counts.get)
    return "\n"


def mixed_endings(text):
    """Whether `text` uses more than one kind of line ending."""
    crlf = text.count("\r\n")
    return sum(bool(count) for count in (text.count("\n") - crlf, crlf, text.count("\r") - crlf)) > 1


def keep_endings(content, before):
    """A whole new text for a file that held `before`: LF content takes a CRLF file's endings.

    Content that names a carriage return is taken as meant.
    """
    if before is None or content is None or "\r" in content or _dominant(before) != "\r\n":
        return content
    return content.replace("\n", "\r\n")


def replace_excerpt(text, old, new):
    """(matches of `old` in the LF view of `text`, the edited text or None unless exactly one).

    Only the matched span changes. `new` takes the dominant line ending of the MATCHED SPAN
    (so a span inside a mixed file keeps what it had), or the file's dominant ending when the
    span holds no line break (a single-line match).
    """
    flat, target = lf(text), lf(old)
    matches = flat.count(target) if target else 0
    if matches != 1:
        return matches, None
    # LF positions of the CRLF pairs: each one before an LF position adds one raw character.
    pairs = [found.start() - index for index, found in enumerate(re.finditer("\r\n", text))]
    start = flat.index(target)
    start, end = (at + bisect_left(pairs, at) for at in (start, start + len(target)))
    eol = _dominant(text[start:end], text)
    return 1, text[:start] + lf(new).replace("\n", eol) + text[end:]
