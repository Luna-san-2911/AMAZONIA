"""Interactive account onboarding. Never ingest account passwords or tokens.

All external authentication is delegated to the provider's own trusted CLI.
In particular, Entire export and Obsidian Sync change external state,
so neither is enabled automatically by signing in.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

from .storage import Blocked, Store
from .managed_clients import client_command, install_client


def _interactive():
    if not sys.stdin.isatty():
        raise Blocked("Account setup requires a human-operated terminal")


def _yes(question: str, *, default: bool = False) -> bool:
    suffix = " [Y/n]: " if default else " [y/N]: "
    while True:
        answer = input(question + suffix).strip().lower()
        if not answer:
            return default
        if answer in {"y", "yes"}:
            return True
        if answer in {"n", "no"}:
            return False
        print("Please answer yes or no.")


def _available(binary):
    return shutil.which(binary)


def _command(state, binary):
    system = _available(binary)
    managed = client_command(state, binary)
    # A broken system install must not shadow a verified managed replacement
    # on subsequent setup runs.
    if system and _healthy_client([system], binary):
        return [system]
    if managed and (not system or managed != [system]):
        return managed
    return [system] if system else None


def _healthy_client(command, name):
    return _run([*command, "--version"] if name == "gh" else
                [*command, "--help"] if name == "ob" else
                [*command, "version"], quiet=True)


def _ensure_client(state, name, *, interactive=True):
    found = _command(state, name)
    if found and _healthy_client(found, name):
        return found
    if found:
        print("Existing " + name + " executable failed its health check; offering repair.")
    if not interactive:
        return None
    description = {"ob": "Obsidian Headless", "gh": "GitHub CLI",
                   "entire": "Entire CLI"}[name]
    print(description + " is not installed.")
    if not _yes("Install " + description + " for your user account?"):
        print(description + ": installation skipped. Local configuration is unchanged.")
        return None
    print("Downloading and verifying " + description + " before enabling its login flow.")
    try:
        executable = (install_client(state, name, repair=True) if found
                      else install_client(state, name))
        print(description + " installed and verified.")
        return executable
    except (Blocked, OSError, subprocess.SubprocessError) as exc:
        print(description + ": installation unsuccessful: " + str(exc))
        return None


def _run(argv, *, timeout=600, quiet=False):
    """Trusted fixed argv only, no shell, no password/token forwarding."""
    try:
        if quiet:
            proc = subprocess.run(argv, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  timeout=30, check=False)
        else:
            proc = subprocess.run(argv, timeout=timeout, check=False)
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def github(state, *, interactive=True):
    if interactive:
        _interactive()
    gh = _ensure_client(state, "gh", interactive=interactive)
    if not gh:
        print("GitHub: CLI not available; retry with amazonia setup github.")
        return "pending: gh not installed"
    if _run([*gh, "auth", "status"], quiet=True):
        print("GitHub: authentication verified through GitHub CLI.")
        return "connected"
    if not interactive or not _yes("Sign in to GitHub through the official CLI/browser?"):
        print("GitHub: not connected.")
        return "not connected"
    print("GitHub CLI will handle browser login and credentials.")
    if _run([*gh, "auth", "login", "--web"], timeout=600) and _run(
            [*gh, "auth", "status"], quiet=True):
        print("GitHub: authentication verified.")
        return "connected"
    print("GitHub: authentication not verified. Retry with: gh auth login --web")
    return "pending: authentication"


def obsidian(state, *, interactive=True):
    if interactive:
        _interactive()
    from .installation import setup_vault, vault_path
    current = vault_path(state)
    print("Current Obsidian vault directory: " + str(current))
    if interactive and _yes("Change this vault directory?"):
        setup_vault(state, show_current=False)
    path = vault_path(state)
    if not path.is_dir():
        print("Obsidian: local vault missing. Run amazonia install or setup vault.")
        return "pending: local vault"
    print("Obsidian: local Markdown vault ready at " + str(path))
    if not interactive or not _yes("Connect an Obsidian account for optional Sync?"):
        print("Obsidian: local-only mode (no account required).")
        return "local-only"
    ob = _ensure_client(state, "ob", interactive=interactive)
    if not ob:
        print("Obsidian: Headless CLI unavailable. Local notes remain operational.")
        return "pending: ob not installed"
    print("Obsidian Headless will request account credentials directly.")
    if not _run([*ob, "login"], timeout=600):
        print("Obsidian: login not confirmed; local notes remain available.")
        return "pending: authentication"
    if not _run([*ob, "sync-list-remote"], quiet=True):
        print("Obsidian: account login completed; Sync access not verified.")
        return "pending: sync access"
    print("Obsidian: account access verified. No vault synchronization was enabled.")
    print("To enable Sync, back up the vault first; avoid running desktop Sync")
    print("and Headless Sync on the same folder/device.")
    return "connected: sync not enabled"


def entire(state, *, interactive=True):
    if interactive:
        _interactive()
    executable = _ensure_client(state, "entire", interactive=interactive)
    if not executable:
        print("Entire: CLI not available; retry with amazonia setup entire.")
        return "pending: entire not installed"
    if not interactive or not _yes("Connect your Entire account using its official CLI?"):
        print("Entire: not changed. Account login is optional for read-only Trail review.")
        return "skipped"
    print("Entire CLI will handle account login. No repository hooks will be enabled.")
    if not _run([*executable, "login"], timeout=600):
        print("Entire: login was not confirmed.")
        return "pending: authentication"
    print("Entire: login completed. Repository mirroring and external transcript export")
    print("remain disabled until explicitly enabled for an approved project.")
    return "login completed; project not enabled"


def summary(state):
    """Live, non-secret checks. Never persist or echo auth tokens."""
    from .installation import vault_path
    vault = vault_path(state)
    installed = {
        "AI model": "not configured",
        "Obsidian local vault": "ready" if vault.is_dir() else "not initialized",
        "GitHub CLI": "connected" if _command(state, "gh") and _run(
            [*_command(state, "gh"), "auth", "status"], quiet=True) else "not verified",
        "Obsidian Headless": "available" if _command(state, "ob") else "not installed",
        "Entire CLI": "available" if _command(state, "entire") else "not installed",
    }
    from .onboarding import load_home
    installed["AI model"] = load_home(state) or "not configured"
    for name, status in installed.items():
        print(f"  {name}: {status}")
    print("Entire account authorization, Obsidian Sync and live provider inference")
    print("are not certified by installation checks alone.")
    return installed


def all_accounts(state):
    """One guided setup; failures in optional accounts do not undo Home setup."""
    _interactive()
    from .onboarding import setup as setup_model, load_home
    print("\nAMAZONIA — Guided Setup")
    print("AI provider · Obsidian · GitHub · Entire · Sandbox · Autonomy · SSH · Context")
    print("Optional steps ask before changing anything; press Enter to skip one.")
    print("The context and verification steps only check.\n")
    steps = {}
    print("[1/9] AI provider")
    selected = load_home(state)
    if selected:
        from .providers import credential_name, credential_scope, read_credential
        import os
        scope = credential_scope(selected)
        print("Current AI model: " + selected)
        key = credential_name(scope)
        if key:
            if read_credential(scope):
                source = ("environment variable" if os.environ.get(key)
                          else "operating system credential vault")
                print(key + " already configured via " + source + "; value hidden.")
            else:
                print(key + " is not yet configured; reconfigure the AI provider.")
    change_model = not selected or _yes("Change the AI provider/model?")
    try:
        if change_model:
            setup_model(state)
            steps["AI provider"] = "configured"
        else:
            from .onboarding import ensure_credential
            if credential_name(scope) and not read_credential(scope):
                print("Recovering missing credential for the selected model.")
                steps["AI provider"] = ("configured" if ensure_credential(scope)
                                        else "pending: API key missing")
            else:
                steps["AI provider"] = "already configured"
    except (Blocked, OSError, subprocess.SubprocessError, ValueError) as exc:
        steps["AI provider"] = "pending: " + str(exc)
        print("AI provider setup incomplete; continuing with optional accounts.")
    print("\n[2/9] Obsidian")
    try:
        steps["Obsidian"] = obsidian(state, interactive=True)
    except (Blocked, OSError, subprocess.SubprocessError, ValueError) as exc:
        steps["Obsidian"] = "pending: " + str(exc)
    print("\n[3/9] GitHub")
    try:
        steps["GitHub"] = github(state, interactive=True)
    except (Blocked, OSError, subprocess.SubprocessError, ValueError) as exc:
        steps["GitHub"] = "pending: " + str(exc)
    print("\n[4/9] Entire")
    try:
        steps["Entire"] = entire(state, interactive=True)
    except (Blocked, OSError, subprocess.SubprocessError, ValueError) as exc:
        steps["Entire"] = "pending: " + str(exc)
    _optional_steps(state, steps)
    print("\n[9/9] Runtime verification")
    # All essential offline checks and one read-only provider probe happen
    # inside setup. Never make an inference request or spend model credits.
    from .onboarding import verify_runtime
    try:
        ready = verify_runtime(state, probe_provider=True)
    except (Blocked, OSError, subprocess.SubprocessError, ValueError) as exc:
        print("FAIL  Runtime validation could not complete: " + str(exc))
        steps["Verification"] = "failed: " + str(exc)
        ready = 1
    steps.setdefault("Verification", "failed: see the FAIL lines above" if ready else "done")
    from .setup_steps import print_summary
    print_summary(steps, ready, Store(state))
    return ready


def _optional_steps(state, steps):
    """Sandbox, autonomy, SSH and context: each optional, skippable and safe to re-run."""
    from .onboarding import configured_model
    from .setup_steps import autonomy_step, context_step, sandbox_step, ssh_step
    store = Store(state)
    model = configured_model(state)
    for number, name, title, step in (
            (5, "Sandbox", "Offline test sandbox", lambda: sandbox_step(store, _yes)),
            (6, "Autonomy", "Autonomy", lambda: autonomy_step(store, model, _yes)),
            (7, "SSH Remote", "HPC Remote (SSH)", lambda: ssh_step(state, store, _yes)),
            (8, "Context", "Context", lambda: context_step(store, model))):
        print(f"\n[{number}/9] {title}")
        try:
            steps[name] = step()
        except (Blocked, OSError, subprocess.SubprocessError, ValueError) as exc:
            steps[name] = "failed: " + str(exc)
