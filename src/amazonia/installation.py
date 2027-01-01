"""One Home installation and coding runtime."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from .storage import Blocked, Store


def _invoke(argv, *, cwd=None, timeout=1800, env=None):
    print("Preparing " + Path(str(argv[0])).name + " ...", flush=True)
    subprocess.run([str(x) for x in argv], cwd=cwd, check=True, timeout=timeout, env=env)


def vault_path(state):
    store = Store(state)
    rec = store.get("runtime", "vault", {})
    return Path(rec.get("path", Path.home() / "AMAZONIA_Vault")).expanduser().resolve()


def setup_vault(state, *, show_current=True):
    if not sys.stdin.isatty():
        raise Blocked("Vault setup requires an interactive terminal")
    store = Store(state)
    old = vault_path(state)
    default = (Path.home() / "AMAZONIA_Vault").resolve()
    if show_current:
        print("Current notes folder: " + str(old))
    if old.name.lower() in {"y", "yes", "n", "no"}:
        print("The current vault path ends in '" + old.name +
              "'. This may have been entered accidentally.")
        print("AMAZONIA will not move or delete any files in that folder.")
    print("Enter a new folder path, or type 'default' to use " + str(default))
    print("Press Enter to keep the current vault unchanged.")
    while True:
        raw = input("New notes folder: ").strip().strip('"')
        if raw.lower() in {"y", "yes", "n", "no"}:
            print("Please enter a folder path, 'default', or press Enter.")
            continue
        root = default if raw.lower() == "default" else (
            Path(raw).expanduser().resolve() if raw else old)
        if root.exists() and not root.is_dir():
            print("That path is a file, not a directory.")
            continue
        break
    # Previously acknowledged notes are relative to their original vault.
    # Never silently redirect them to a different directory.
    if root != old and store.items("memory_receipts"):
        raise Blocked("Existing memory receipts require explicit vault migration")
    if root != old:
        answer = input("Use " + str(root) + " as the new vault? Old folder is preserved [y/N]: ")
        if answer.strip().lower() not in {"y", "yes"}:
            print("Vault unchanged: " + str(old))
            return 0
    root.mkdir(parents=True, exist_ok=True)
    store.put("runtime", "vault", {"path": str(root)})
    print("Memory vault: " + str(root))
    if root != old:
        print("Previous vault was not deleted or moved: " + str(old))
    print("This folder stores local Markdown notes.")
    return 0


def install(state):
    """Verify and install Home components."""
    store = Store(state)
    with store.transaction("home-install"):
        from .egin_install import install_egin
        from .outcomes import record as outcome
        # A stopped upgrade must not leave a previous success as the latest observation.
        store.put("runtime", "installation_check", outcome("home_installation",
                  [("Home checks completed", True, None)],
                  next_step="Inspect the installer failure or interruption and rerun amazonia install"))
        install_egin(store)
        _invoke([sys.executable, "-c", "import paramiko, keyring; import amazonia.chat, amazonia.egin_runtime"], timeout=60)
        _invoke([sys.executable, "-m", "pip", "check"], timeout=60)
        from .home import Home
        vault = vault_path(state)
        Home(Path(state), vault)
        store.put("runtime", "vault", {"path": str(vault)})
        record = store.get("runtime", "installation", {})
        record.update(home_python=sys.executable, vault=str(vault))
        # Health observations change on every run. Keep the installation identity idempotent.
        store.put("runtime", "installation", record)
        store.put("runtime", "installation_check", outcome("home_installation", [
            ("pinned runtime installed", True, bool(store.get("runtime", "egin"))),
            ("dependency check", True, True), ("imports and Home initialization", True, True)]))
    from .managed_code import provision_tests, test_runtime_available
    try:
        if not test_runtime_available(store) and not provision_tests(store):
            print("Offline code tests need a Linux Docker engine or amazonia setup sandbox.")
    except (Blocked, OSError, subprocess.SubprocessError) as exc:
        print("Optional test sandbox unavailable: " + str(exc))
    print("Home, Egin and the local notes folder installed.")
    print("Run amazonia setup to configure accounts and verify runtime readiness.")
    return 0


def component_status(state):
    """Actual import/CLI checks; distinguish installation from authorization."""
    store = Store(state)
    result = {}
    try:
        from .egin_runtime import verified_binary
        binary, _sha = verified_binary(store)
        subprocess.run([str(binary), "--version"], capture_output=True, check=True, timeout=15)
        result["Egin"] = "installed"
    except (Blocked, OSError, subprocess.SubprocessError):
        result["Egin"] = "missing or failed; run amazonia install"
    vault = vault_path(state)
    result["Notes folder"] = str(vault) if vault.is_dir() else "missing; run amazonia install"
    from .managed_clients import client_command
    for label, binary in (("GitHub CLI", "gh"), ("Entire CLI", "entire")):
        cmd = client_command(state, binary)
        probe = ([*cmd, "--version"] if binary == "gh" else [*cmd, "version"]) if cmd else None
        if not probe:
            result[label] = "not installed; run amazonia setup to install"
        else:
            try:
                health = subprocess.run(probe, stdin=subprocess.DEVNULL,
                                        capture_output=True, timeout=15, check=False)
                result[label] = ("installed (account status not verified)"
                                 if health.returncode == 0 else
                                 "unhealthy; run amazonia setup to repair")
            except (OSError, subprocess.SubprocessError):
                result[label] = "unhealthy; run amazonia setup to repair"
    result["SSH profiles"] = str(len(store.items("ssh_profiles")))
    result["Agent tools"] = "scoped capabilities (no host shell)"
    from .managed_code import test_runtime_available
    try:
        result["Offline tests"] = ("available" if test_runtime_available(store)
                                   else "needs Docker / setup sandbox")
    except Blocked:
        result["Offline tests"] = "configured test wrapper failed verification"
    return result
