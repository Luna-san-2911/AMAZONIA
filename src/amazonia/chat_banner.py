"""Trusted chat banner: route, mode, sandbox, context, turn, approvals and cluster owners.

Terminal output only. Nothing here reaches the model, its prompt, tool specs or Egin
settings. The banner reads the local store and the shipped agent settings: it never
contacts a Remote, a provider or Docker, and reads no credential. A section whose
source fails shows as unavailable, so the banner never stops chat from starting.
Values read from the store are reduced to one printable line before display, and
every row fits in 100 characters.
"""
from __future__ import annotations

import os
import shutil
import sys
import textwrap
import tomllib
from pathlib import Path
from urllib.parse import urlsplit

from . import autonomy
from .chat_terminal import _terminal_text
from .context_compaction import TRIGGER
from .covered_routes import cloud_offload, endpoint_host, free_route
from .project_authorization import ACTIVE
from .providers import CLOUD_URL, NAVIGATOR_URL, parse_model
from .readable_outputs import when
from .skill_assets import AGENT
from .storage import Blocked, ident

NAMES = {"ollama-local": "Ollama (local)", "ollama-cloud": "Ollama Cloud",
         "openai": "OpenAI", "anthropic": "Anthropic"}
GATEWAYS = {urlsplit(NAVIGATOR_URL).hostname: "NaviGator"}
UNFINISHED_SSH = {"blocked", "running"}
# Owners whose dispatch or controller state must be reconciled before they count as active.
DISPATCH = {"dispatch_intent", "dispatch_uncertain"}
RUNNING = ACTIVE - DISPATCH - {"unresolved"}
EXPECTED = (Blocked, OSError, ValueError, KeyError, TypeError, AttributeError)
LABEL, WIDTH = 11, 100
SEPARATOR = "  |  "
TEXT = WIDTH - 2 - LABEL


def _clean(value, limit=80) -> str:
    """One printable line: terminal escapes removed, line breaks folded."""
    text = " ".join(_terminal_text(str(value)).split())
    return text if len(text) <= limit else text[:limit - 3] + "..."


def _encoding() -> str:
    encoding = getattr(sys.stdout, "encoding", None) or "ascii"
    try:
        "".encode(encoding)
    except LookupError:
        return "ascii"
    return encoding


def _dot() -> str:
    """A middle dot where stdout can encode it; an ASCII console gets a hyphen."""
    try:
        "\u00b7".encode(_encoding())
        return " \u00b7 "
    except UnicodeEncodeError:
        return " - "


def _printable(text) -> str:
    """Characters stdout cannot encode become '?', so printing never raises at chat start."""
    encoding = _encoding()
    return text.encode(encoding, "replace").decode(encoding)


def _state(store) -> str:
    """Terminal commands name a non-default state directory as a placeholder, never its path."""
    try:
        default = (Path.home() / ".amazonia").resolve()
    except RuntimeError:  # No resolvable home directory: name the flag.
        return " --state <dir>"
    return "" if Path(store.root).resolve() == default else " --state <dir>"


def route(model) -> list[str]:
    """Friendly route name and cost class; a BYOK endpoint is shown as its host only."""
    provider, name = parse_model(model)
    name = _dot() + _clean(name)
    if provider == "byok":
        host = endpoint_host(model)
        if host in GATEWAYS:
            return [GATEWAYS[host] + name + "  |  provider route (" + host + ")"]
        return ["BYOK " + host + name + "  |  provider route"]
    label = NAMES.get(provider, provider) + name
    if free_route(model):
        return [label + "  |  free, runs on this computer"]
    if cloud_offload(model):
        return [label + "  |  provider route (cloud tag, runs on " + urlsplit(CLOUD_URL).hostname + ")"]
    return [label + "  |  provider route (" + endpoint_host(model) + ")"]


def mode(store, model) -> list[str]:
    state = _state(store)
    try:
        grant = autonomy.workspace_grant(store)
    except Blocked:
        return [f"Workspace autonomy record invalid: amazonia autonomy revoke{state}, then grant again"]
    more, base = autonomy.AUTONOMOUS, autonomy.SUPERVISED
    if not grant:
        return [f"Supervised: up to {base.experiments} experiments x {base.experiment_seconds} s and "
                f"{base.repairs_max} repairs per approved coding task",
                f"Workspace autonomy is off; it allows {more.experiments} x {more.experiment_seconds} s and "
                f"{more.repairs_max} repairs  |  amazonia autonomy grant{state}"]
    paid = bool(model) and not free_route(model)
    return [f"Workspace autonomy ON  |  turn off: amazonia autonomy revoke{state}",
            f"Offline Docker sandbox: {more.experiments} experiments x {more.experiment_seconds} s and "
            f"{more.repairs_max} repairs per approved coding task",
            "Every coding task still needs approval"
            + ("; model calls on a paid route still cost" if paid else "")]


def sandbox(store) -> list[str]:
    """Recorded sandbox readiness only; Docker itself is never probed here."""
    image = store.get("runtime", "test_image", {})
    parts = (["test image verified at setup"] if isinstance(image, dict) and image.get("smoke_passed")
             else ["no verified test image: amazonia setup sandbox" + _state(store)])
    parts.append("Docker on PATH (engine not probed)" if shutil.which("docker")
                 else "Docker not found on PATH")
    if os.environ.get("AMAZONIA_TEST_SANDBOX"):
        parts.append("operator test wrapper configured")
    return ["  |  ".join(parts)]


def checkpoint_key(store, session, egin_session=None):
    """This session's Egin checkpoint, resolved as `amazonia sessions` binds it."""
    if egin_session:
        return ident(egin_session)
    row = store.get("interactive_sessions", ident(session))
    alias = row.get("egin_id") if isinstance(row, dict) else None
    return ident(alias) if isinstance(alias, str) else None


def _checkpoint(store, session, egin_session):
    key = checkpoint_key(store, session, egin_session)
    state = store.get("egin_sessions", key) if key else None
    return key, state if isinstance(state, dict) else None


def _limit(store, model):
    """The limit context_window.limits would apply, read without credentials."""
    configured = store.get("runtime", "context_limits", {}).get(model, {})
    ceiling = tomllib.loads(AGENT.joinpath("agent.toml").read_text(encoding="utf-8"))["context_limit"]
    limit = configured.get("tokens", ceiling)
    return limit if type(limit) is int and 2048 <= limit <= ceiling else None


def context(store, *, model, session, egin_session=None) -> list[str]:
    _, state = _checkpoint(store, session, egin_session)
    usage = state.get("context_usage") if state else None
    usage = usage if isinstance(usage, dict) else {}
    limit = usage.get("limit_tokens")
    if type(limit) is not int or limit <= 0:
        limit = _limit(store, model) if model else None
    size, budget = usage.get("bytes"), usage.get("input_budget_bytes")
    limit_text = f"{limit:,}-token limit" if limit else "limit unknown"
    if type(size) is int and type(budget) is int and budget > 0 and size >= 0:
        return [f"{round(size * 100 / budget)}% of estimated input budget at last step "
                f"(compacts near {round(TRIGGER * 100)}%)  |  {limit_text}"]
    if state and state.get("messages"):
        return [limit_text + "  |  usage not recorded yet"]
    return [limit_text + "  |  new session"]


def _recoverable(store, key, state) -> bool:
    """Mirror egin_checkpoint.recover_local_step: only a step with no recorded effect intent."""
    step = state.get("local_inflight_step")
    intent = store.get("egin_effect_intents", key, {})
    return (state.get("status") == "running" and isinstance(step, str) and len(step) == 32
            and isinstance(intent, dict) and intent.get("step") != step)


def turn(store, *, session, egin_session=None, ssh_unfinished=False) -> list[str]:
    key, state = _checkpoint(store, session, egin_session)
    if not state:
        return []
    status = state.get("status")
    task = state.get("task")
    if state.get("inflight"):
        if _recoverable(store, key, state):
            return ["last turn interrupted before any recorded effect: /resume-turn"]
        return ["last step may have had an effect: needs reconciliation (/work shows it; do not retry)"]
    if status == "running":
        return ["last turn unfinished: " + ("/resume-turn" if ssh_unfinished else "/resume")]
    if status not in (None, "idle", "done"):
        # start_turn and resume_budget both refuse these checkpoints.
        return [f"last turn stopped ({_clean(status, 24)}) and cannot continue  |  start a new chat with "
                f"amazonia chat --new-session{_state(store)} (/work shows it)"]
    if isinstance(task, dict) and task.get("phase") == "blocked":
        return ["last turn blocked by a failed tool: /work"]
    return []


def approvals(store, session) -> list[str]:
    rows = [row for row in store.items("proposals")
            if isinstance(row, dict) and row.get("session") == session]
    pending = sum(row.get("status") == "pending" for row in rows)
    uncertain = [_clean(row.get("id"), 40) for row in rows if row.get("status") == "needs_reconciliation"]
    text = f"{pending} pending: type pending to review" if pending else "none pending"
    if uncertain:
        shown = uncertain[0] if len(uncertain) == 1 else "<id>"
        verb = "needs" if len(uncertain) == 1 else "need"
        text += f"  |  {len(uncertain)} {verb} reconciliation: /work {shown}"
    return [text]


def _recorded(store, row):
    """When Home last wrote this owner's local records (the row or its cached Remote status)."""
    times = []
    for category in ("autonomous_home_projects", "autonomous_home_status"):
        try:
            times.append(store.path(category, row["id"]).stat().st_mtime)
        except FileNotFoundError:
            continue
    return max(times) if times else None


def _aliases(store, rows):
    aliases = []
    for host in sorted({str(row.get("host")) for row in rows}):
        try:
            alias = store.get("hosts", ident(host))["host"]["ssh_alias"]
        except EXPECTED:
            alias = host
        alias = _clean(alias, 24)
        if alias not in aliases:
            aliases.append(alias)
    return ", ".join(aliases[:3]) + (f" and {len(aliases) - 3} more" if len(aliases) > 3 else "")


def cluster(store) -> list[str]:
    """Project owners on Remotes as last recorded locally; no Remote is contacted."""
    rows = [row for row in store.items("autonomous_home_projects") if isinstance(row, dict)]
    owners = [row for row in rows if row.get("status") in RUNNING]
    dispatch = [row for row in rows if row.get("status") in DISPATCH]
    unresolved = [row for row in rows if row.get("status") == "unresolved"]
    if not owners and not dispatch and not unresolved:
        return ["no active project owners recorded"]
    lines = []
    if owners:
        times = [t for t in (_recorded(store, row) for row in owners) if t is not None]
        age = when(min(times)) if times else None
        noun = "project owner" if len(owners) == 1 else "project owners"
        lines.append(f"{len(owners)} {noun} active on {_aliases(store, owners)}"
                     + (f" (oldest record {age[1]})" if age else ""))
    else:
        lines.append("no active project owners recorded")
    attention = []
    if dispatch:
        attention.append(f"{len(dispatch)} dispatch{'' if len(dispatch) == 1 else 'es'} "
                         f"need{'s' if len(dispatch) == 1 else ''} reconciliation")
    if unresolved:
        attention.append(f"{len(unresolved)} unresolved owner{'' if len(unresolved) == 1 else 's'}")
    if attention:
        lines.append("  |  ".join(attention))
    lines.append(f"amazonia projects --refresh{_state(store)} (contacts Remotes)")
    return lines


def _ssh_check(store, session):
    saved = store.get("ssh_verification", ident(session))
    if isinstance(saved, dict) and saved.get("status") in UNFINISHED_SSH:
        return _clean(saved.get("alias"), 60)
    return None


def _section(section, *args, **kwargs):
    try:
        return section(*args, **kwargs)
    except EXPECTED as exc:
        # A banner line is never worth failing chat start; its source is shown elsewhere.
        return [f"unavailable ({type(exc).__name__})"]


def _fit(text, width):
    """Pack '  |  ' segments into rows of `width`; word-wrap only a segment longer than a row."""
    rows = []
    for segment in text.split(SEPARATOR):
        if rows and len(rows[-1]) + len(SEPARATOR) + len(segment) <= width:
            rows[-1] += SEPARATOR + segment
        else:
            rows.extend(textwrap.wrap(segment, width, break_on_hyphens=False) or [""])
    return rows


def _rows(label, texts):
    """Label the first row; every row fits in the 100-character width."""
    rows = []
    for text in texts:
        for part in _fit(text, TEXT):
            rows.append("  " + (label if not rows else "").ljust(LABEL) + part)
    return rows


def lines(store, *, model, session, egin_session=None):
    """(text, style) rows of the banner; a failing section reads as unavailable."""
    ssh_alias = _section(_ssh_check, store, session)
    ssh_alias = ssh_alias if isinstance(ssh_alias, str) else None
    head = _fit(f"AMAZONIA  session {_clean(session, 96)}  |  /status  /help  exit", WIDTH)
    rows = [(text, "bold green") for text in head]
    for label, texts in (
            ("Model", _section(route, model) if model else None),
            ("Mode", _section(mode, store, model)),
            ("Sandbox", _section(sandbox, store)),
            ("Context", _section(context, store, model=model, session=session, egin_session=egin_session)),
            ("Turn", _section(turn, store, session=session, egin_session=egin_session,
                              ssh_unfinished=bool(ssh_alias))),
            ("Approvals", _section(approvals, store, session)),
            ("Cluster", _section(cluster, store))):
        rows.extend((row, None) for row in _rows(label, texts or []))
    if ssh_alias:
        rows.extend((row, "yellow") for row in _rows(
            "SSH", [f"Unfinished SSH check for {ssh_alias}  |  /resume  /verification"]))
    return [(_printable(text), style) for text, style in rows]
