"""Optional guided-setup steps (offline sandbox, autonomy, HPC Remote, context) and the summary.

Each step is skippable and safe to re-run, and returns one status: done, skipped,
"pending: <reason>" or "failed: <reason>". Nothing here starts Docker, contacts a
cluster without the operator's yes, or calls a model; the context step reads only the
model list of a route with a raised ceiling (route_context). `ask` is the setup's yes/no
prompt; the autonomy grant needs the typed word from workspace_mode instead.
"""
from __future__ import annotations

import shutil
import subprocess
import textwrap
import tomllib
from pathlib import Path

from . import autonomy
from .banner_text import clean, rows, section, state_flag
from .chat_banner import route, sandbox
from .context_compaction import TRIGGER
from .context_window import limits
from .route_context import CEILINGS, new_session_ceiling, refresh, with_ceiling
from .skill_assets import AGENT
from .storage import Blocked
from .workspace_mode import current, grant, mode_rows

DOCKER_HINT = "Start a Linux Docker engine (Docker Desktop on Windows), then retry"
EXPECTED = (Blocked, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError)


def prepare_sandbox(store) -> bool:
    """The `amazonia setup sandbox` path: False when no Linux Docker engine answers."""
    from .managed_code import provision_tests
    return provision_tests(store)


def _failed(exc) -> str:
    return "failed: " + clean(exc, 70)


def sandbox_step(store, ask, say=print) -> str:
    say("The coding worker tests patches in a disposable copy inside Docker with the network off.")
    say("The sandbox is free and runs on this computer. AMAZONIA never starts Docker for you.")
    for row in rows("Sandbox", section(sandbox, store)):
        say(row)
    image = store.get("runtime", "test_image", {})
    ready = isinstance(image, dict) and bool(image.get("smoke_passed"))
    download = ("(the first build downloads python:3.12-slim and pytest from PyPI, "
                "up to about 10 minutes)?")
    if not ask(("Rebuild and re-check the offline Docker test sandbox " if ready
                else "Prepare the offline Docker test sandbox now ") + download):
        if not ready:
            say("Sandbox: skipped. Prepare it later with amazonia setup sandbox" + state_flag(store))
        return "done: verified earlier" if ready else "skipped"
    later = "then run amazonia setup sandbox" + state_flag(store)
    if not shutil.which("docker"):
        say("Docker is not installed. Install Docker Desktop (Windows or macOS) or Docker Engine")
        say("(Linux), start it, " + later)
        return "pending: Docker not installed"
    try:
        if prepare_sandbox(store):
            say("Offline test sandbox prepared")
            return "done"
    except EXPECTED as exc:
        say("Sandbox preparation failed: " + clean(exc, 200))
        return _failed(exc)
    say("No Linux Docker engine answered. Start Docker Desktop (Windows or macOS) or the Docker")
    say("service (Linux), " + later)
    return "pending: no Linux Docker engine answered"


def autonomy_step(store, model, ask, say=print) -> str:
    """Grant only on the typed word autonomy; `ask` (default no) only offers to turn it off."""
    state = current(store)
    if state == "workspace":
        for row in mode_rows(store, model):
            say(row)
        if ask("Turn workspace autonomy off and return to supervised mode?"):
            autonomy.set_workspace(store, False)
            say("Supervised mode: workspace autonomy is off.")
            return "done: supervised"
        return "done: workspace autonomy on"
    if grant(store, model, say):
        return "done: workspace autonomy on"
    if state == "invalid":
        return "pending: invalid autonomy record; run amazonia autonomy revoke" + state_flag(store)
    return "skipped: supervised"


def _ssh_records(store):
    return ({str(row.get("alias")): row for row in store.items("ssh_profiles") if isinstance(row, dict)},
            [row for row in store.items("hosts")])


def _changed_alias(before, after) -> str:
    changed = [alias for alias, row in after.items() if before.get(alias) != row]
    return clean(changed[0], 40) if len(changed) == 1 else "<alias>"


def ssh_step(state, store, ask, say=print) -> str:
    flag = state_flag(store)
    say("An HPC Remote lets AMAZONIA run cluster jobs you approve. Setting it up contacts the")
    say("cluster now. amazonia ssh uses SSH keys only; clusters that require Duo or a password")
    say("at login are not supported yet.")
    profiles, hosts = _ssh_records(store)
    if profiles:
        say(f"Saved SSH profiles: {len(profiles)}. Check one with amazonia ssh{flag} --check <alias>.")
    if not ask("Configure an HPC Remote now (runs amazonia ssh)?"):
        say("SSH: skipped. Run amazonia ssh" + flag + " later.")
        return "skipped"
    from .ssh_onboarding import setup_remote
    try:
        code, reason = setup_remote(Path(state)), None
    except KeyboardInterrupt:
        code, reason = None, "interrupted"
    except Exception as exc:  # Any SSH failure is reported; setup continues to its summary.
        code, reason = None, clean(exc, 40)
    saved, registered = _ssh_records(store)
    alias = _changed_alias(profiles, saved)
    if code == 0:
        return "done" if registered != hosts else "done: SSH saved; Remote not installed"
    if reason == "interrupted":
        say("SSH setup interrupted.")
        if saved != profiles:
            say(f"Check the saved profile with amazonia ssh{flag} --check {alias} before retrying.")
        return "skipped: interrupted"
    reason = reason or f"amazonia ssh exited with {code}"
    say(f"SSH setup stopped: {reason}. Check with amazonia ssh{flag} --check {alias} before retrying.")
    return f"failed: {reason}; check with amazonia ssh --check {alias} before retrying"


def _tool_specs():
    """The chat's tool definitions; create_tools only defines closures, so no Home is opened."""
    from .core_tools import create_tools
    from .egin_bridge import Capabilities
    return Capabilities(create_tools(None, None, "setup")).specs


def _observe_context(store, model, say) -> None:
    """For a route with a raised ceiling only: read its context length from its model list."""
    if model not in CEILINGS:
        return
    say(f"Reading this route's context length from its model list (/v1/models): new sessions use "
        f"{CEILINGS[model]:,}")
    say("tokens only if the provider reports at least that much. No model is called.")
    for line in textwrap.wrap(clean(refresh(store, model)["message"], 400), 92):
        say(line)


def context_step(store, model, say=print) -> str:
    """The route's context limit and estimated input budget for a new session.

    Only for a route with a raised ceiling (route_context.CEILINGS) does this read the
    route's own model list and record the reported length; for every other route it is
    read-only.
    """
    if not model:
        say("No model configured yet; the context limit is shown once a model is chosen.")
        return "skipped: no model configured"
    try:
        _observe_context(store, model, say)
        shipped = tomllib.loads(AGENT.joinpath("agent.toml").read_text(encoding="utf-8"))
        settings = with_ceiling(shipped, new_session_ceiling(store, model))
        limit, budget = limits(store, model, settings, _tool_specs())
    except EXPECTED as exc:
        say("Context limit unavailable: " + clean(exc, 200))
        return _failed(exc)
    for row in rows("Model", section(route, model)):
        say(row)
    say(f"AMAZONIA uses up to {limit:,} tokens of context on this route (the model may support more).")
    if settings is shipped:
        say(f"Estimated input budget: about {budget:,} bytes of text per step (roughly {budget // 3:,}")
        say("tokens), after the reply reserve and the tool definitions.")
    else:
        say(f"Estimated input budget for new sessions: about {budget:,} bytes of text per step, after")
        say("the reply reserve and the tool definitions. It counts 1.75 bytes per token so that")
        say("numeric data fits; ordinary text has fewer tokens per byte, so compaction starts")
        say("well before the limit. Existing sessions keep the limit they started with.")
    say(f"When the conversation passes {round(TRIGGER * 100)}% of that budget, earlier steps are replaced by a")
    say("short summary of your requests, recent receipts and excerpts; the full messages are")
    say("archived in your Home state and can be read back.")
    say("See per-step use with: amazonia trace <session>" + state_flag(store))
    return f"done: {limit:,}-token limit"


def _status(text) -> str:
    """One of done, skipped, pending: <reason> or failed: <reason>."""
    text = clean(text, 100)
    if text in {"done", "skipped"} or text.startswith(("done: ", "skipped: ", "pending: ", "failed: ")):
        return text
    return ("skipped: " if text == "not connected" else "done: ") + text


def print_summary(steps, ready, store, say=print):
    """The final output of guided setup: every step's status, then the next command."""
    width = max(len(name) for name in steps)
    say("\nSetup summary")
    for name, status in steps.items():
        say("  " + name.ljust(width) + "  " + _status(status))
    flag = state_flag(store)
    failed = ", ".join(name for name, status in steps.items() if _status(status).startswith("failed: "))
    if ready:
        say(f"Setup needs attention: {failed or 'Verification'} failed. Existing vaults and account "
            "settings were preserved.")
        say(f"Next: fix the failed steps, run amazonia setup{flag} again, then amazonia chat{flag}")
        return
    if failed:
        say(f"Setup complete except: {failed} failed; retry with amazonia setup{flag}. Steps marked "
            "pending or skipped can be finished later.")
    else:
        say("Setup complete. Steps marked pending or skipped can be finished later.")
    say(f"Next: amazonia chat{flag}")
