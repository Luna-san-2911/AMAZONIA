"""Home-only configuration and offline diagnostics; never run provider calls here."""
import getpass
import importlib
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from .storage import atomic_bytes, read_json, write_json, Blocked

KEYS = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}

def config_path(state):
    return Path(state).expanduser() / "home-config.json"

def load_home(state, model=None):
    cfg = read_json(config_path(state), {})
    selected = model or os.environ.get("AMAZONIA_MODEL") or cfg.get("model")
    if selected:
        key = KEYS.get(selected.split(":", 1)[0])
        if key and not os.environ.get(key):
            secret = config_path(state).parent / (key + ".secret")
            if secret.exists():
                if os.name != "nt" and secret.stat().st_mode & 0o077:
                    raise Blocked("Credential file must have user-only permissions")
                os.environ[key] = secret.read_text(encoding="utf-8").strip()
    return selected

def setup(state):
    if not sys.stdin.isatty():
        raise Blocked("Setup requires an interactive terminal")
    path = config_path(state)
    old = read_json(path, {}).get("model", "")
    model = input(f"Model (openai:model or anthropic:model) [{old}]: ").strip() or old
    if not re.fullmatch(r"(openai|anthropic):[A-Za-z0-9_.:/-]+", model):
        raise Blocked("Choose a supported provider:model")
    key = KEYS[model.split(":", 1)[0]]
    if not os.environ.get(key):
        secret = getpass.getpass(f"{key} (blank to keep existing or configure externally): ").strip()
        if secret:
            if os.name == "nt":
                raise Blocked("On Windows configure the key in your environment instead")
            atomic_bytes(path.parent / (key + ".secret"), secret.encode("utf-8"))
    write_json(path, {"model": model})
    print("Home model saved. Run amazonia check; no provider request was made.")
    return 0

def check(state, model=None):
    selected = load_home(state, model)
    failures = []
    for name in ("deepagents", "langgraph.checkpoint.sqlite", "langchain_openai", "langchain_anthropic"):
        try:
            importlib.import_module(name)
            print(f"PASS  {name}")
        except Exception:
            failures.append(name)
            print(f"FAIL  {name}")
    key = KEYS.get((selected or "").split(":", 1)[0])
    if not selected or not key or not os.environ.get(key):
        failures.append("model credentials")
        print("FAIL  Supported model and credential not configured; run amazonia setup")
    else:
        print("PASS  Model and credential present (not authenticated)")
    for exe in ("git", "ssh"):
        if not shutil.which(exe):
            failures.append(exe)
            print(f"FAIL  {exe}")
        else:
            print(f"PASS  {exe}")
    for exe in ("pi", "conda", "mamba", "apptainer", "singularity", "docker"):
        print(f"INFO  {exe}: {'available' if shutil.which(exe) else 'not on PATH'}")
    for name in ("AMAZONIA_PI_SANDBOX", "AMAZONIA_EVOLUTION_SANDBOX"):
        print(f"INFO  {name}: {'configured, not certified' if os.environ.get(name) else 'not configured'}")
    try:
        result = subprocess.run([sys.executable, "-m", "pip", "check"], capture_output=True,
                                text=True, timeout=60)
        pip_ok = result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        pip_ok = False
    if not pip_ok:
        failures.append("pip check")
    print("PASS  pip check" if pip_ok else "FAIL  pip check")
    print("Offline checks only; HPC, provider authentication and sandbox validation are separate.")
    return int(bool(failures))
