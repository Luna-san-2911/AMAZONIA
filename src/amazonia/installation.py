"""One Home installation, independent evolution and coding runtimes."""
from __future__ import annotations

import importlib.util
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

from .storage import Blocked, Store, checksum, contained

NODE_VERSION = "24.11.1"
PI_PACKAGE = "@earendil-works/pi-coding-agent"
PI_VERSION = "1.7.0"
EVOLUTION_IMPORT = ("from shinka.core import ShinkaEvolveRunner, EvolutionConfig; "
                    "from shinka.database import DatabaseConfig; "
                    "from shinka.launch import LocalJobConfig; import amazonia.evolution")


def _invoke(argv, *, cwd=None, timeout=1800, env=None):
    print("Preparing " + Path(str(argv[0])).name + " ...", flush=True)
    subprocess.run([str(x) for x in argv], cwd=cwd, check=True, timeout=timeout, env=env)


def _python(prefix):
    return prefix / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _node_paths(root):
    if os.name == "nt":
        return root / "node.exe", root / "node_modules/npm/bin/npm-cli.js"
    return root / "bin/node", root / "lib/node_modules/npm/bin/npm-cli.js"


def _existing_node():
    command = shutil.which("node")
    if not command:
        return None
    node = Path(command).resolve()
    try:
        version = subprocess.check_output([str(node), "--version"], text=True, timeout=10).strip()
    except (OSError, subprocess.SubprocessError):
        return None
    if not version.startswith("v24."):
        return None
    npm = shutil.which("npm")
    candidates = [node.parent / "node_modules/npm/bin/npm-cli.js",
                  node.parent.parent / "lib/node_modules/npm/bin/npm-cli.js"]
    if npm and os.name != "nt":
        candidates.append(Path(npm).resolve())
    for candidate in candidates:
        if candidate.is_file() and candidate.suffix == ".js":
            return node, candidate.resolve()
    return None


def _download(url, target, limit):
    with urllib.request.urlopen(url, timeout=90) as response, target.open("wb") as out:
        total = 0
        while True:
            block = response.read(1024 * 1024)
            if not block:
                break
            total += len(block)
            if total > limit:
                raise Blocked("Node download exceeded expected size")
            out.write(block)


def _portable_node(root):
    machine = platform.machine().lower()
    arch = {"amd64": "x64", "x86_64": "x64", "aarch64": "arm64", "arm64": "arm64"}.get(machine)
    system = {"Windows": "win", "Linux": "linux", "Darwin": "darwin"}.get(platform.system())
    if not system or not arch:
        raise Blocked("Install Node.js 24 for this platform before rerunning amazonia install")
    label = f"node-v{NODE_VERSION}-{system}-{arch}"
    destination = root / label
    node, npm = _node_paths(destination)
    if destination.exists():
        if not node.is_file() or not npm.is_file():
            raise Blocked("Existing Node runtime incomplete; reconcile before reinstalling")
        return node, npm
    root.mkdir(parents=True, exist_ok=True)
    suffix = ".zip" if system == "win" else ".tar.xz"
    name = label + suffix
    base = f"https://nodejs.org/dist/v{NODE_VERSION}/"
    with tempfile.TemporaryDirectory(prefix="node-", dir=root) as temp:
        tmp = Path(temp)
        sums = tmp / "SHASUMS256.txt"
        archive = tmp / name
        _download(base + "SHASUMS256.txt", sums, 100_000)
        rows = [line.split() for line in sums.read_text().splitlines()]
        hashes = [row[0] for row in rows if len(row) == 2 and row[1] == name]
        if len(hashes) != 1:
            raise Blocked("Official Node checksum missing")
        _download(base + name, archive, 100_000_000)
        if checksum(archive) != hashes[0]:
            raise Blocked("Node archive checksum mismatch")
        if system == "win":
            with zipfile.ZipFile(archive) as z:
                for member in z.infolist():
                    if not member.filename.startswith(label + "/"):
                        raise Blocked("Unexpected Node archive path")
                    contained(tmp, member.filename)
                z.extractall(tmp)
        else:
            with tarfile.open(archive) as tar:
                if any(not (x.name == label or x.name.startswith(label + "/")) for x in tar):
                    raise Blocked("Unexpected Node archive path")
                tar.extractall(tmp, filter="data")
        candidate = tmp / label
        n, p = _node_paths(candidate)
        if not n.is_file() or not p.is_file():
            raise Blocked("Node archive is incomplete")
        candidate.rename(destination)
    return node, npm


def pi_command(store):
    rec = store.get("runtime", "installation", {})
    argv = rec.get("pi")
    if argv and len(argv) == 2 and all(Path(x).is_file() for x in argv):
        return list(argv)
    # Preserve existing operator-installed Pi deployments.
    path = shutil.which("pi")
    if path:
        return [path]
    raise Blocked("Pi is not installed; run amazonia install")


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
    """Install Pi locally, Shinka in a separate interpreter, initialize memory.

    No credentials, scientific data, SSH connections, or paid model calls.
    Fail with a nonzero exit if an essential installation check fails.
    """
    store = Store(state)
    root = store.root / "runtime"
    repo = Path(repository or Path(__file__).resolve().parents[2])
    source = str(repo) if (repo / "pyproject.toml").is_file() else "amazonia-research"
    with store.transaction("home-install"):
        root.mkdir(parents=True, exist_ok=True)
        node, npm = _existing_node() or _portable_node(root)
        pi_root = root / "pi"
        pi_root.mkdir(exist_ok=True)
        env = dict(os.environ)
        env["PATH"] = str(node.parent) + os.pathsep + env.get("PATH", "")
        _invoke([node, npm, "install", "--prefix", pi_root, "--no-fund", "--no-audit",
                 "--save-exact", PI_PACKAGE + "@" + PI_VERSION], timeout=600, env=env)
        package_root = pi_root / "node_modules" / PI_PACKAGE
        metadata = json.loads((package_root / "package.json").read_text(encoding="utf-8"))
        if metadata.get("version") != PI_VERSION:
            raise Blocked("Unexpected Pi version")
        bin_entry = metadata["bin"]
        entry = bin_entry["pi"] if isinstance(bin_entry, dict) else bin_entry
        cli = contained(package_root, entry)
        if not cli.is_file():
            raise Blocked("Pi executable missing")
        _invoke([node, cli, "--version"], timeout=30, env=env)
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
        _invoke([sys.executable, "-c", "import deepagents, paramiko; import amazonia.chat"], timeout=60)
        _invoke([sys.executable, "-m", "pip", "check"], timeout=60)
        from .home import Home
        vault = vault_path(state)
        Home(Path(state), vault)
        store.put("runtime", "vault", {"path": str(vault)})
        store.put("runtime", "installation", {"pi": [str(node), str(cli)],
                  "pi_version": PI_VERSION, "evolution_python": str(python),
                  "home_python": sys.executable, "vault": str(vault)})
    from .managed_code import provision_tests
    if not provision_tests(store):
        print("Docker not running: managed editing is available; offline tests need amazonia setup sandbox.")
    print("Home, Pi, ShinkaEvolve and local Obsidian-compatible memory installed.")
    print("Run amazonia setup to configure accounts and verify runtime readiness.")
    return 0


def component_status(state):
    """Actual import/CLI checks; distinguish installation from authorization."""
    store = Store(state)
    result = {}
    try:
        cmd = pi_command(store)
        subprocess.run([*cmd, "--version"], capture_output=True, check=True, timeout=15)
        result["Pi"] = "installed"
    except (Blocked, OSError, subprocess.SubprocessError):
        result["Pi"] = "missing or failed; run amazonia install"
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
    result["Pi sandbox"] = "configured (not certified)" if os.environ.get("AMAZONIA_PI_SANDBOX") else "managed code tools (no host shell)"
    from .managed_code import docker_available
    result["Offline tests"] = "available" if store.get("runtime", "test_image", {}).get("smoke_passed") and docker_available() else "needs Docker / setup sandbox"
    result["Evolution sandbox"] = "configured (not certified)" if os.environ.get("AMAZONIA_EVOLUTION_SANDBOX") else "not configured"
    return result
