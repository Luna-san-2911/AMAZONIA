"""Interactive account onboarding. Never ingest account passwords or tokens.

All external authentication is delegated to the provider's own trusted CLI.
In particular, Entire session capture and Obsidian Sync change external state,
so neither is enabled automatically by signing in.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

from .storage import Blocked, Store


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
    gh = _available("gh")
    if not gh:
        print("GitHub: GitHub CLI (gh) not found. Install it from https://cli.github.com/")
        print("Then run: amazonia setup github")
        return "pending: gh not installed"
    if _run([gh, "auth", "status"], quiet=True):
        print("GitHub: authentication verified through GitHub CLI.")
        return "connected"
    if not interactive or not _yes("Sign in to GitHub through the official CLI/browser?"):
        print("GitHub: not connected.")
        return "not connected"
    print("GitHub CLI will handle browser login and credentials.")
    if _run([gh, "auth", "login", "--web"], timeout=600) and _run(
            [gh, "auth", "status"], quiet=True):
        print("GitHub: authentication verified.")
        return "connected"
    print("GitHub: authentication not verified. Retry with: gh auth login --web")
    return "pending: authentication"


def obsidian(state, *, interactive=True):
    if interactive:
        _interactive()
    from .installation import setup_vault, vault_path
    if interactive and _yes("Choose or change the local Obsidian vault directory?"):
        setup_vault(state)
    path = vault_path(state)
    if not path.is_dir():
        print("Obsidian: local vault missing. Run amazonia install or setup vault.")
        return "pending: local vault"
    print("Obsidian: local Markdown vault ready at " + str(path))
    if not interactive or not _yes("Connect an Obsidian account for optional Sync?"):
        print("Obsidian: local-only mode (no account required).")
        return "local-only"
    ob = _available("ob")
    if not ob:
        print("Obsidian Headless (ob) is not installed. Requires Node.js 22+.")
        print("Install with: npm install -g obsidian-headless")
        print("Then run: amazonia setup obsidian")
        return "pending: ob not installed"
    print("Obsidian Headless will request account credentials directly.")
    if not _run([ob, "login"], timeout=600):
        print("Obsidian: login not confirmed; local notes remain available.")
        return "pending: authentication"
    if not _run([ob, "sync-list-remote"], quiet=True):
        print("Obsidian: account login completed; Sync access not verified.")
        return "pending: sync access"
    print("Obsidian: account access verified. No vault synchronization was enabled.")
    print("To enable Sync, back up the vault first; avoid running desktop Sync")
    print("and Headless Sync on the same folder/device.")
    return "connected: sync not enabled"


def entire(state, *, interactive=True):
    if interactive:
        _interactive()
    executable = _available("entire")
    if not executable:
        print("Entire: CLI not found. Install from https://docs.entire.com/")
        print("Then run: amazonia setup entire")
        return "pending: entire not installed"
    if not interactive or not _yes("Connect your Entire account using its official CLI?"):
        print("Entire: not changed. Account login is optional for local capture.")
        return "skipped"
    print("Entire CLI will handle account login. No repository hooks will be enabled.")
    if not _run([executable, "login"], timeout=600):
        print("Entire: login was not confirmed.")
        return "pending: authentication"
    print("Entire: login completed. Repository mirroring and session capture")
    print("remain disabled until explicitly enabled for an approved project.")
    return "login completed; project not enabled"


def summary(state):
    """Live, non-secret checks. Never persist or echo auth tokens."""
    from .installation import vault_path
    store = Store(state)
    vault = vault_path(state)
    installed = {
        "AI model": "configured" if store.get("noop", "noop", None) else "check with amazonia check",
        "Obsidian local vault": "ready" if vault.is_dir() else "not initialized",
        "GitHub CLI": "connected" if _available("gh") and _run(
            [_available("gh"), "auth", "status"], quiet=True) else "not verified",
        "Obsidian Headless": "available" if _available("ob") else "not installed",
        "Entire CLI": "available" if _available("entire") else "not installed",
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
    print("AI provider · Obsidian · GitHub · Entire")
    print("SSH remains a separate command: amazonia setup ssh\n")
    steps = {}
    selected = load_home(state)
    if not selected or _yes("Change the AI provider/model?"):
        print("\n[1/4] AI provider")
        setup_model(state)
        steps["AI provider"] = "configured"
    else:
        steps["AI provider"] = "already configured"
    print("\n[2/4] Obsidian")
    steps["Obsidian"] = obsidian(state, interactive=True)
    print("\n[3/4] GitHub")
    steps["GitHub"] = github(state, interactive=True)
    print("\n[4/4] Entire")
    steps["Entire"] = entire(state, interactive=True)
    print("\nSetup summary:")
    for name, status in steps.items():
        print("  " + name + ": " + status)
    print("Run 'amazonia check' to verify the installed runtime.")
    return 0
