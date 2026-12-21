"""One Home installation, independent evolution and coding runtimes."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

from .storage import Blocked, Store

EVOLUTION_IMPORT = ("from shinka.core import ShinkaEvolveRunner, EvolutionConfig; "
                    "from shinka.database import DatabaseConfig; "
                    "from shinka.launch import LocalJobConfig; import amazonia.evolution")


def _invoke(argv, *, cwd=None, timeout=1800, env=None):
    print("Preparing " + Path(str(argv[0])).name + " ...", flush=True)
    subprocess.run([str(x) for x in argv], cwd=cwd, check=True, timeout=timeout, env=env)


def _check_evolution(python):
    # Shinka creates ~/docker_cache just by importing its SLURM module.
    # A status check must not touch the researcher's home or credentials.
    from .managed_code import clean_environment
    with tempfile.TemporaryDirectory(prefix="amazonia-evolution-check-") as directory:
        env = {**clean_environment(), "HOME": directory, "USERPROFILE": directory,
               "MPLCONFIGDIR": directory, "XDG_CACHE_HOME": directory}
        subprocess.run([str(python), "-I", "-c", EVOLUTION_IMPORT], cwd=directory, env=env,
                       check=True, capture_output=True, timeout=90)


def _python(prefix):
    return prefix / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def evolution_python(store):
    rec = store.get("runtime", "installation", {})
    selected = rec.get("evolution_python")
    if selected:
        if not Path(selected).is_file():
            raise Blocked("Recorded ShinkaEvolve environment missing; run amazonia install --with-evolution")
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


def install(state, *, repository=None, with_evolution=False):
    """Verify Home and update optional evolution support only when requested."""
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
        if with_evolution:
            repo = Path(repository or Path(__file__).resolve().parents[2])
            if not (repo / "pyproject.toml").is_file() or not (repo / "src/amazonia").is_dir():
                raise Blocked("Install the reviewed AMAZONIA checkout with pip install -e '.[agents]' "
                              "before running install --with-evolution")
            python = (Path(record["evolution_python"]) if record.get("evolution_python")
                      else _python(store.root / "runtime" / "evolution"))
            if not python.is_file():
                prefix = python.parent.parent
                if prefix.exists():
                    raise Blocked("Existing evolution environment incomplete: " + str(prefix))
                _invoke([sys.executable, "-m", "venv", prefix], timeout=120)
            _invoke([python, "-m", "pip", "install", str(repo) + "[evolution]"])
            _invoke([python, "-m", "pip", "check"], timeout=60)
            _check_evolution(python)
            store.put("runtime", "installation", {**record, "evolution_python": str(python)})
            print("Optional ShinkaEvolve installation verified.")
    from .managed_code import provision_tests, test_runtime_available
    try:
        if not test_runtime_available(store) and not provision_tests(store):
            print("Offline code tests need a Linux Docker engine or amazonia setup sandbox.")
    except (Blocked, OSError, subprocess.SubprocessError) as exc:
        print("Optional test sandbox unavailable: " + str(exc))
    print("Home, Egin and local Obsidian-compatible memory installed.")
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
        _check_evolution(python)
        result["ShinkaEvolve"] = "installed"
    except (Blocked, OSError, subprocess.SubprocessError):
        result["ShinkaEvolve"] = "optional; run amazonia install --with-evolution"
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
