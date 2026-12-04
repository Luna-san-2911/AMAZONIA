"""One Home installation, independent evolution and coding runtimes."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from .storage import Blocked, Store

EVOLUTION_IMPORT = ("from shinka.core import ShinkaEvolveRunner, EvolutionConfig; "
                    "from shinka.database import DatabaseConfig; "
                    "from shinka.launch import LocalJobConfig; import amazonia.evolution")


def _invoke(argv, *, cwd=None, timeout=1800, env=None):
    print("Preparing " + Path(str(argv[0])).name + " ...", flush=True)
    subprocess.run([str(x) for x in argv], cwd=cwd, check=True, timeout=timeout, env=env)


def _python(prefix):
    return prefix / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def evolution_python(store):
    rec = store.get("runtime", "installation", {})
    selected = rec.get("evolution_python")
    if selected:
        if not Path(selected).is_file():
            raise Blocked("Recorded ShinkaEvolve environment missing; run amazonia install")
        return selected
    return sys.executable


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
        print("Current Obsidian vault directory: " + str(old))
    if old.name.lower() in {"y", "yes", "n", "no"}:
        print("The current vault path ends in '" + old.name +
              "'. This may have been entered accidentally.")
        print("AMAZONIA will not move or delete any files in that folder.")
    print("Enter a new folder path, or type 'default' to use " + str(default))
    print("Press Enter to keep the current vault unchanged.")
    while True:
        raw = input("New Obsidian vault directory: ").strip().strip('"')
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
    print("Open this folder in Obsidian if desired. An Obsidian account is not needed for local notes.")
    return 0


def install(state, *, repository=None):
    """Install Egin, isolated evolution support and local memory.

    No credentials, scientific data, SSH connections, or paid model calls.
    Fail with a nonzero exit if an essential installation check fails.
    """
    store = Store(state)
    root = store.root / "runtime"
    repo = Path(repository or Path(__file__).resolve().parents[2])
    source = str(repo) if (repo / "pyproject.toml").is_file() else "amazonia-research"
    with store.transaction("home-install"):
        root.mkdir(parents=True, exist_ok=True)
        from .egin_install import install_egin
        install_egin(store)
        evolution = root / "evolution"
        python = _python(evolution)
        if not evolution.exists():
            _invoke([sys.executable, "-m", "venv", evolution], timeout=120)
        if not python.is_file():
            raise Blocked("Existing evolution environment incomplete; reconcile before reinstalling")
        # Shinka has independent constraints, including pure-Python source
        # distributions. Never merge this dependency solve into Home.
        _invoke([python, "-m", "pip", "install", "--upgrade", "pip"], timeout=300)
        spec = source + "[evolution]"
        _invoke([python, "-m", "pip", "install", spec], timeout=1800)
        _invoke([python, "-m", "pip", "check"], timeout=60)
        _invoke([python, "-c", EVOLUTION_IMPORT], timeout=90)
        _invoke([sys.executable, "-c", "import paramiko, keyring; import amazonia.chat, amazonia.egin_runtime"], timeout=60)
        _invoke([sys.executable, "-m", "pip", "check"], timeout=60)
        from .home import Home
        vault = vault_path(state)
        Home(Path(state), vault)
        store.put("runtime", "vault", {"path": str(vault)})
        store.put("runtime", "installation", {"evolution_python": str(python),
                  "home_python": sys.executable, "vault": str(vault)})
    from .managed_code import provision_tests
    if not provision_tests(store):
        print("Docker not running: managed editing is available; offline tests need amazonia setup sandbox.")
    print("Home, Egin, ShinkaEvolve and local Obsidian-compatible memory installed.")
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
    try:
        python = evolution_python(store)
        subprocess.run([python, "-c", EVOLUTION_IMPORT], capture_output=True, check=True, timeout=30)
        result["ShinkaEvolve"] = "installed"
    except (Blocked, OSError, subprocess.SubprocessError):
        result["ShinkaEvolve"] = "missing or failed; run amazonia install"
    vault = vault_path(state)
    result["Obsidian vault"] = str(vault) if vault.is_dir() else "missing; run amazonia install"
    from .managed_clients import client_command
    for label, binary in (("Obsidian Headless", "ob"), ("GitHub CLI", "gh"),
                          ("Entire CLI", "entire")):
        cmd = client_command(state, binary)
        probe = ([*cmd, "--version"] if binary == "gh" else
                 [*cmd, "--help"] if binary == "ob" else
                 [*cmd, "version"]) if cmd else None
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
    result["Evolution sandbox"] = "configured (not certified)" if os.environ.get("AMAZONIA_EVOLUTION_SANDBOX") else "not configured"
    return result
