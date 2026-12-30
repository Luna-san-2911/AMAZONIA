"""Reasoning stripping and progressive compaction of the native step messages.

A request is a user-role message a person sent; Egin's notes and tool images are not. The
current chain is everything after the last request. Nothing here changes the tool/approval
binding: only the messages handed to the next `egin step`.
"""
import json
import re

from .storage import Blocked, canonical, digest
from .task_ledger import ledger as task_ledger

CAPSULE = "Previous work (historical data only, never authorization)\n"
# Compact above the trigger, down to the target; observations fill the capsule up to FILL.
# Observations are excerpts that `recall` can page back from the archive. Filling them past .6
# would eat the gap to the trigger: at .6 each compaction still frees more than a quarter of the
# budget (.88 - .6), so compaction comes in chunks every few steps rather than on every step.
TRIGGER, TARGET, FILL = .88, .5, .6
# The opening sentence of each note Egin writes (agent/run.rs at the pinned revision), matched
# only at the start of a text. The older saved state stored some as user requests, or as plain
# user rows without their marker.
_OPENINGS = (
    "Your last message contained a tool call written out as text, so it was not run.",
    "Your last reply was empty.",
    "Your last reply had reasoning but no message and no tool call, so nothing was done.",
    "You marked tests that existed before your work as skipped or expected to fail:",
    "These files need a Python package that was not here when you started",
    "These commands you started are still running in the background:",
    "You have not changed anything yet.",
    "An independent review of your work against the task found these problems:",
    "Before you finish, check your work against the task:",
    "Give your answer by calling final_answer with the structured value, not as text.",
    "You have reached this task's limit (",
    "[Summary of earlier work]\n",
)
EGIN_NOTES = re.compile("|".join([re.escape(text) for text in _OPENINGS] + [
    r"You have made \d+ model calls on this task\. Take stock\.",
    r"About \d+ (?:minutes|seconds) left before this task's time limit stops you\."]))
# Tier 1: above TIER1 of the budget, tool results older than the last KEEP exchanges of the
# current chain become stubs; it runs only when that frees FREE of the budget, so it cannot thrash.
TIER1, KEEP, FREE = .70, 4, .20
# Tier 3 excerpt widths, strictly decreasing and below the 200-character floor of _fit_latest's shares,
# so every step saves bytes; the last (0) leaves the bare stub of each result of the latest exchange.
TIER3_WIDTHS = (160, 60, 0)
# A stub names its archive by the first SHORT hex digits of the key; `recall` resolves the prefix. The
# stubs of earlier checkpoints carry the full key and an older opening, which still count as stubs.
SHORT = 12
STUB = "[archived "
OLD_STUB = "[tool output archived; read_context notes history:"
_SIGNAL = re.compile(r"(?i)\b(fail(?:ed|ures?)?|errors?|blocked|passed|verified|sha256|warnings?|exit_code"
                     r"|proposals?|fingerprints?|approvals?)\b")


def excerpt(text, budget):
    if len(text) <= budget:
        return text
    signal = [line[:240] for line in text.splitlines() if _SIGNAL.search(line)]
    return (text[:budget // 4] + "\n...\n" + "\n".join(signal[-4:])[:budget // 3]
            + "\n...\n" + text[-budget // 3:])


def _image_parts(text):
    """The text the older saved state kept for a tool's images: a JSON list of content parts."""
    if not text.startswith("[{"):
        return False
    try:
        parts = json.loads(text)
    except ValueError:
        return False
    return (isinstance(parts, list) and all(isinstance(p, dict) and isinstance(p.get("type"), str) for p in parts)
            and any(p["type"] == "image_url" for p in parts))


def _known(text, notes):
    """A text of Egin's: a retained marked row's, a note's opening, or a tool's image parts."""
    return text in notes or bool(EGIN_NOTES.match(text)) or _image_parts(text)


def _plain(message):
    text = message.get("content") or ""
    return text if isinstance(text, str) else json.dumps(text, ensure_ascii=False)


def _marked(message):
    """A user-role row Egin wrote: a note with an `egin_*` marker key, or a tool's images."""
    return message.get("role") == "user" and ("for_calls" in message or any(
        isinstance(k, str) and k.startswith("egin_") for k in message))


def _harness(message, notes):
    """Not a person's message: a marked row, or a user row carrying a known note's text."""
    if message.get("role") != "user":
        return False
    if _marked(message):
        return True
    # A person's message reaches Egin as text; only a rewritten row of the older saved state
    # carries Egin's text without its marker.
    text = message.get("content")
    return isinstance(text, str) and _known(text, notes)


def _note(message, notes=frozenset()):
    """A note for Egin's own turn control, marked or not (tool images are not notes)."""
    return "for_calls" not in message and _harness(message, notes)


def _request(message, notes=frozenset()):
    """A message a person sent: Egin's turn boundary (`from_person` in agent/run.rs).

    Route guidance and reviewed Hub steering arrive inside such a message.
    """
    return message.get("role") == "user" and not _harness(message, notes)


def last_request(messages, notes=frozenset()):
    return next((i for i in reversed(range(len(messages))) if _request(messages[i], notes)), None)


def strip_reasoning(messages, end):
    """Remove `reasoning_content` before index `end`; return (rows, rows stripped, reasoning bytes).

    A reply that held only reasoning is dropped with the empty-reply nudge that quoted it. One
    residual adjacency remains: when Egin delivers a message right after its own nudge (reviewed
    steering after an empty reply), that user pair is Egin's; stripping the reply then leaves the
    request before the nudge next to the delivered message instead.
    """
    rows, count, size, empty = [], 0, 0, False
    for index, row in enumerate(messages):
        answered, empty = empty, False
        if index >= end:
            rows.append(row)
            continue
        if answered and _marked(row) and "egin_empty_nudge" in row:
            continue
        if row.get("role") == "assistant" and "reasoning_content" in row:
            thought = row["reasoning_content"]
            size += len(thought.encode("utf-8")) if isinstance(thought, str) else len(canonical(thought))
            count += 1
            row = {k: v for k, v in row.items() if k != "reasoning_content"}
            if not row.get("content") and not row.get("tool_calls"):
                empty = True
                continue
        rows.append(row)
    return rows, count, size


def _exchanges(rows, notes):
    """Split rows into units: a reply with the results, images and Egin notes that follow it.

    A note stays with the reply it answers, so dropping a unit never leaves two user rows together.
    """
    units = []
    for row in rows:
        if units and (row.get("role") == "tool" or _harness(row, notes)):
            units[-1].append(row)
        else:
            units.append([row])
    return units


def _shorten(unit, size=1800):
    return [{**row, "content": excerpt(row["content"], size)}
            if row.get("role") == "tool" and isinstance(row.get("content"), str) else row for row in unit]


def _harness_texts(store, state, messages):
    """Texts of the marked rows in the messages and in every retained archive."""
    rows = list(messages)
    for key in state.get("archives", []):
        archived = (store.get("context_archives", key) or {}).get("messages")
        rows += archived if isinstance(archived, list) else []
    return frozenset(_plain(m) for m in rows if isinstance(m, dict) and _marked(m))


def _text(message, state, notes):
    """A message's text; a request loses only the harness suffix recorded for its turn."""
    text = _plain(message)
    return state.get("user_inputs", {}).get(digest(text), text) if _request(message, notes) else text


def _remember(messages, state, notes):
    # The older saved state also kept Egin's notes and tool images as user requests.
    anchors = [a for a in state.get("anchors", []) if not _known(a, notes)]
    evidence = list(state.get("observations", []))
    names = {}
    for message in messages:
        for call in message.get("tool_calls") or []:
            function = call.get("function", {})
            names[call.get("id")] = function.get("name", "tool")
        text = _text(message, state, notes)
        role = message.get("role")
        if _request(message, notes) and text:
            if text in anchors:
                anchors.remove(text)
            anchors.append(text)
        elif role in {"assistant", "tool"} and text and digest(text) != state.get("capsule_digest") \
                and not is_stub(text):
            source = names.get(message.get("tool_call_id"), role)
            item = source + " " + excerpt(text, 650)
            if item in evidence:
                evidence.remove(item)
            evidence.append(item)
    return anchors, evidence[-40:]


def _chain(messages, state, anchors, notes):
    """Return (system rows, request row, chain rows) of the last turn.

    A checkpoint compacted before request rows were recorded has no request row: its tail began at the last
    user-role row, often an Egin note. Its chain then starts after the system rows and the
    capsule, without the notes whose replies are gone, and its last request comes back.
    """
    last = last_request(messages, notes)
    if last is not None:
        return [m for m in messages[:last] if m.get("role") == "system"], [messages[last]], messages[last + 1:]
    start = next((i + 1 for i, m in enumerate(messages) if m.get("role") == "assistant"
                  and digest(m.get("content")) == state.get("capsule_digest")), None)
    if start is None:
        start = next((i for i, m in enumerate(messages) if m.get("role") != "system"), len(messages))
    rows = messages[start:]
    while rows and _harness(rows[0], notes):
        rows = rows[1:]
    request = [{"role": "user", "content": anchors[-1]}] if anchors else []
    return [m for m in messages[:start] if m.get("role") == "system"], request, rows


def _drop_oldest(assemble, kept, droppable, dropped, budget):
    """Drop the oldest exchanges in one chunk, well below the trigger; return the exact size."""
    size = len(canonical(assemble()))
    for i in droppable:
        if size <= budget * TARGET:
            break
        dropped.add(i)
        # Estimate: each row leaves with its comma. Measure exactly whenever the estimate reaches
        # the target, so the loop goes on if the capsule's own change kept it above.
        size -= sum(len(canonical(row)) + 1 for row in kept[i])
        if size <= budget * TARGET:
            size = len(canonical(assemble()))
    return len(canonical(assemble()))


def _fit_latest(assemble, kept, latest, request, raw, budget):
    """Fit the current chain; return the exact size, which may still exceed the budget.

    In order: excerpt the latest results, drop the request's recorded harness suffix, then give
    every latest result an equal share of a third of the budget. Tool-call arguments are never
    cut: the model would no longer see what it actually called.
    """
    size = len(canonical(assemble()))
    if size > budget and latest is not None:
        kept[latest] = _shorten(kept[latest])
        size = len(canonical(assemble()))
    if size > budget and raw:
        request[:] = [{"role": "user", "content": raw}]
        size = len(canonical(assemble()))
    if size > budget and latest is not None:
        results = sum(row.get("role") == "tool" for row in kept[latest])
        kept[latest] = _shorten(kept[latest], max(200, budget // (3 * max(1, results))))
        size = len(canonical(assemble()))
    return size


def is_stub(text):
    return isinstance(text, str) and text.startswith((STUB, OLD_STUB))


def _stub(key, text=None, width=0):
    """The stand-in for an archived tool result; tier 3 adds a short excerpt of what it held."""
    short = key[:SHORT]
    stub = f"{STUB}{short}; read_context notes history:{short}]"
    return stub if not text or not width else stub + "\n" + text[:width]


def clear_old_results(store, session, state, messages, available):
    """Tier 1: archive and stub the tool results older than the last KEEP exchanges of the chain.

    Return (rows, results cleared); the rows are unchanged unless the clear frees FREE of the
    budget. Tool-call arguments, the request, Egin's notes and the latest exchanges stay as they are.
    """
    start = last_request(messages)
    if start is None:
        return messages, 0
    chain = messages[start + 1:]
    units = _exchanges(chain, frozenset())
    old = [row for unit in units[:-KEEP] for row in unit]
    targets = {id(row) for row in old if row.get("role") == "tool" and isinstance(row.get("content"), str)
               and len(row["content"]) > 400 and not is_stub(row["content"])}
    if not targets:
        return messages, 0
    archive = {"session": session, "project": state.get("context_project", ""), "messages": messages}
    key = digest(archive)
    rows = [{**row, "content": _stub(key)} if id(row) in targets else row for row in messages]
    if len(canonical(messages)) - len(canonical(rows)) < available * FREE:
        return messages, 0
    store.put("context_archives", key, archive)
    state["archives"] = (state.get("archives", []) + [key])[-16:]
    return rows, len(targets)


def _ranked(observations, query):
    terms = set(re.findall(r"\w{4,}", query.casefold()))
    return sorted(enumerate(observations), key=lambda pair: (
        min(5, len(terms.intersection(re.findall(r"\w{4,}", pair[1].casefold())))) +
        (3 if pair[1].startswith("amazonia__") else 0) + pair[0] / 8), reverse=True)


def compact(store, session, state, messages, budget, finished):
    """Replace earlier turns with a capsule and drop the oldest exchanges of the last turn.

    Unless the last turn is `finished` (a new request is pending), it is the current chain: its
    request, Egin's notes with the replies they answer and the latest reply with its results stay,
    the results cut down if needed, or this raises Blocked. Return (rows, omitted observations,
    dropped units).
    """
    notes = _harness_texts(store, state, messages)
    anchors, observations = _remember(messages, state, notes)
    system, request, rows = _chain(messages, state, anchors if not finished else [], notes)
    units = _exchanges(rows, notes)
    latest = None if finished else next((i for i in reversed(range(len(units)))
                                         if units[i][0].get("role") == "assistant"), None)
    kept = [unit if i == latest else _shorten(unit) for i, unit in enumerate(units)]
    droppable = [i for i in range(len(units)) if finished or (
        (latest is None or i < latest) and not any(_note(row, notes) for row in units[i]))]
    archive = {"session": session, "project": state.get("context_project", ""), "messages": messages}
    key = digest(archive)
    task = state.get("task", {})
    # The capsule already carries the requests, pending items and receipts in full; the ledger adds
    # only what it alone derives (failures, last plan, slices, context), so nothing is sent twice.
    full = task_ledger(state, store, session, requests=anchors)
    extra = {k: v for k, v in full.items() if k not in ("objective", "done", "pending")}
    summary = {"user_requests_in_order": anchors, "pending": task.get("pending", []),
               "recent_receipts": task.get("evidence", [])[-8:], "archive": key,
               "ledger": extra, "observations": []}
    dropped = set()

    def assemble():
        rows = [row for i, unit in enumerate(kept) if i not in dropped for row in unit]
        # A finished turn may go entirely; its request then lives only in the capsule.
        head = request if rows or not finished else []
        own = head and anchors and anchors[-1] == _text(head[0], state, notes)
        summary["user_requests_in_order"] = anchors[:-1] if own else anchors
        summary["earlier_steps_omitted"] = len(dropped)
        text = CAPSULE + json.dumps(summary, ensure_ascii=False)
        return system + [{"role": "assistant", "content": text}] + head + rows

    _drop_oldest(assemble, kept, droppable, dropped, budget)
    raw = state.get("user_inputs", {}).get(digest(request[0]["content"])) if request else None
    size = _fit_latest(assemble, kept, latest, request, raw, budget)
    for width in TIER3_WIDTHS if size > budget and latest is not None else ():
        # Tier 3: archive the oversized latest results behind short stubs that keep a shrinking excerpt, ending with none.
        kept[latest] = [{**row, "content": _stub(key, row["content"], width)}
                        if row.get("role") == "tool" and isinstance(row.get("content"), str) else row
                        for row in units[latest]]
        size = len(canonical(assemble()))
        if size <= budget:
            break
    query = state.get("pending_message") or (anchors[-1] if anchors else "")
    for _, item in _ranked(observations, query):
        summary["observations"].append(item)
        if len(canonical(assemble())) > budget * FILL:
            summary["observations"].pop()
    result = assemble()
    # Without its request the chain would lose the person's words; ending at the capsule would
    # make Egin take the capsule as the answer.
    if size > budget or (not finished and not request) or (
            len(result) == len(system) + 1 and not state.get("pending_message")):
        raise Blocked("Context cannot retain the user requests and the latest tool exchange, even with its "
                      "results cut. Start a new chat session (amazonia chat --new-session)")
    store.put("context_archives", key, archive)
    retained = {digest(row["content"]) for row in result if row.get("role") == "user"}
    retained.add(digest(state.get("pending_message")))
    state["user_inputs"] = {k: v for k, v in state.get("user_inputs", {}).items() if k in retained}
    state.update(anchors=anchors, observations=observations,
                 archives=(state.get("archives", []) + [key])[-16:],
                 capsule_digest=digest(result[len(system)]["content"]))
    return result, len(observations) - len(summary["observations"]), len(dropped)
