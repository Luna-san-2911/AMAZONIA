"""Home-only provider setup and offline diagnostics (no paid API calls)."""
from __future__ import annotations

import getpass
import importlib
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from .providers import KEYS, PROVIDERS, available_models, parse_model, read_credential, save_credential
from .storage import atomic_bytes, read_json, write_json, Blocked

def config_path(state):
    return Path(state).expanduser() / "home-config.json"

def load_home(state, model=None):
    cfg = read_json(config_path(state), {})
    selected = model or os.environ.get("AMAZONIA_MODEL") or cfg.get("model")
    if selected:
        provider, _ = parse_model(selected)
        key = KEYS.get(provider)
        if key and not os.environ.get(key) and not read_credential(provider):
            # Backward compatibility for legacy Unix Home credentials.
            secret = config_path(state).parent / (key + ".secret")
            if secret.exists():
                if os.name != "nt" and secret.stat().st_mode & 0o077:
                    raise Blocked("Credential file must have user-only permissions")
                os.environ[key] = secret.read_text(encoding="utf-8").strip()
    return selected

def choose_model(provider: str, previous: str = "") -> str:
    discovered = []
    if provider in ("ollama-cloud", "ollama-local"):
        try:
            discovered = available_models(provider)
        except Blocked as exc:
            print(str(exc))
        if discovered:
            print("Available Ollama models:")
            for i, item in enumerate(discovered[:25], 1):
                print(f"  {i:2d}. {item}")
            if len(discovered) > 25:
                print("Additional models omitted; type an exact model ID.")
    model = input(f"Model name or list number [{previous}]: ").strip() or previous
    if model.isdigit() and discovered and 1 <= int(model) <= min(25, len(discovered)):
        model = discovered[int(model)-1]
    parse_model(provider + ":" + model)
    return model

def ensure_credential(provider: str) -> bool:
    """Repair missing provider credentials; never show or persist the secret."""
    key = KEYS.get(provider)
    if not key:
        return True
    existing = read_credential(provider)
    if existing:
        source = "environment variable" if os.environ.get(key) else "operating system credential vault"
        print(f"{key} already configured via {source}; the value is hidden.")
        if os.environ.get(key):
            print("To change this key, update the environment variable outside AMAZONIA.")
            print("Reusing the existing key for this setup.")
        elif input("Replace the saved API key? [y/N]: ").strip().lower() in {"y", "yes"}:
            replacement = getpass.getpass(f"New {key}: ").strip()
            if not replacement:
                print("Existing credential preserved; replacement was empty.")
            else:
                save_credential(provider, replacement)
                print(f"{key} updated in the operating system credential vault.")
        else:
            print(f"{key} reused without modifying it.")
        return True
    print(f"{key} is missing for {provider}.")
    supplied = getpass.getpass(f"Enter {key} (input hidden; Enter to defer): ").strip()
    if not supplied:
        print(f"{key} remains missing. Cloud model execution is unavailable.")
        return False
    save_credential(provider, supplied)
    print(f"{key} securely saved in the operating system credential vault.")
    return True


def setup(state):
    if not sys.stdin.isatty():
        raise Blocked("Setup requires an interactive terminal")
    path = config_path(state)
    old = read_json(path, {}).get("model", "")
    current_provider, current_name = ("", "")
    if old:
        current_provider, current_name = parse_model(old)
    print("Providers: openai, anthropic, ollama-cloud, ollama-local")
    selection = input("Provider: ").strip()
    if not selection:
        raise Blocked("Choose a provider: " + ", ".join(PROVIDERS))
    if ":" in selection:
        provider, specified_name = parse_model(selection)
    else:
        provider = selection
        if provider not in PROVIDERS:
            raise Blocked("Unsupported provider. Choose: " + ", ".join(PROVIDERS))
        specified_name = ""
    if not ensure_credential(provider):
        raise Blocked(f"{KEYS[provider]} missing; model selection was not changed.")
    previous = specified_name or (current_name if provider == current_provider else "")
    name = specified_name or choose_model(provider, previous)
    selected = provider + ":" + name
    parse_model(selected)
    write_json(path, {"model": selected})
    print(f"Default model saved: {selected}")
    print("Run amazonia check; API authentication and inference were not tested.")
    return 0

def model_list(state, provider=None):
    selected = load_home(state)
    active = parse_model(selected)[0] if selected else None
    provider = provider or active
    if provider not in ("ollama-cloud", "ollama-local"):
        raise Blocked("Use 'amazonia models --provider ollama-cloud' or 'ollama-local'")
    models = available_models(provider)
    print(f"Available {provider} models:")
    for name in models:
        print("  " + name)
    if not models:
        print("No models returned. For local Ollama, pull a model first.")
    return 0

def switch_model(state, selected):
    old = load_home(state)
    if old and selected.split(":", 1)[0] not in PROVIDERS:
        provider, _ = parse_model(old)
        selected = provider + ":" + selected
    provider, _ = parse_model(selected)
    if provider in KEYS and not read_credential(provider):
        # Allow legacy Unix credentials as well as the OS keyring.
        legacy = config_path(state).parent / (KEYS[provider] + ".secret")
        if not legacy.exists():
            raise Blocked("Configure credentials with amazonia setup first")
    write_json(config_path(state), {"model": selected})
    print(f"Selected model: {selected} (new chat sessions use this default)")
    return 0

def installation_identity():
    """Display installed distribution and source revision without guessing."""
    try:
        from importlib.metadata import version
        installed = version("amazonia-research")
    except Exception:
        from . import __version__
        installed = __version__
    source = Path(__file__).resolve().parents[2]
    try:
        if not (source / ".git").exists():
            return installed, "not available (packaged or non-Git installation)"
        result = subprocess.run(
            ["git", "-C", str(source), "rev-parse", "--short=12", "HEAD"],
            capture_output=True, text=True, timeout=5, check=False)
        revision = getattr(result, "stdout", "").strip() if result.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        revision = ""
    return installed, revision or "not available (packaged or non-Git installation)"


def check(state, model=None, *, live=False, inference=False):
    if inference and not live:
        raise Blocked("Inference verification requires --live and explicit consent.")
    selected = load_home(state, model)
    version, revision = installation_identity()
    print(f"INFO  AMAZONIA installed version: {version}")
    print(f"INFO  Source revision: {revision}")
    print(f"INFO  Python executable: {sys.executable}")
    failures = []
    for name in ("deepagents", "langgraph.checkpoint.sqlite"):
        try:
            importlib.import_module(name)
            print(f"PASS  {name}")
        except ImportError:
            failures.append(name)
            print(f"FAIL  {name}")
    try:
        provider, _ = parse_model(selected)
    except Blocked:
        provider = None
        failures.append("model")
        print("FAIL  Choose a model with amazonia setup")
    if provider:
        module = "langchain_anthropic" if provider == "anthropic" else "langchain_openai"
        try:
            importlib.import_module(module)
            print(f"PASS  {module}")
        except ImportError:
            failures.append(module)
            print(f"FAIL  {module}")
        key = KEYS.get(provider)
        if provider == "ollama-local":
            print("PASS  Local Ollama does not require an API key (server not contacted)")
        elif key and (read_credential(provider) or (config_path(state).parent / (key + ".secret")).exists()):
            print(f"PASS  {key} configured (not authenticated)")
        else:
            failures.append("model credentials")
            print("FAIL  Model API key missing; run amazonia setup")
    for exe in ("git", "ssh"):
        if not shutil.which(exe):
            failures.append(exe)
            print(f"FAIL  {exe}")
        else:
            print(f"PASS  {exe}")
    for exe in ("pi", "conda", "mamba", "apptainer", "singularity", "docker", "ollama"):
        print(f"INFO  {exe}: {'available' if shutil.which(exe) else 'not on PATH'}")
    for name in ("AMAZONIA_PI_SANDBOX", "AMAZONIA_EVOLUTION_SANDBOX"):
        print(f"INFO  {name}: {'configured, not certified' if os.environ.get(name) else 'not configured'}")
    try:
        result = subprocess.run([sys.executable, "-m", "pip", "check"],
                                capture_output=True, text=True, timeout=60)
        pip_ok = result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        pip_ok = False
    if not pip_ok:
        failures.append("pip check")
    print("PASS  pip check" if pip_ok else "FAIL  pip check")
    from .installation import component_status
    for component, status in component_status(state).items():
        missing = status.startswith("missing") and component in {"Pi", "ShinkaEvolve", "Obsidian vault"}
        if missing:
            failures.append(component)
        print(f"{'FAIL' if missing else 'INFO'}  {component}: {status}")
    if live:
        if not selected:
            failures.append("live model")
            print("FAIL  Cannot verify provider without a selected model")
        else:
            from .live_check import verify_model
            try:
                result = verify_model(selected, inference=inference)
                prefix = "INFO" if selected.startswith("ollama-cloud:") and not inference else "PASS"
                print(prefix + "  " + result)
            except Blocked as exc:
                failures.append("live model")
                print("FAIL  " + str(exc))
    else:
        print("Offline only; cloud credentials, local server, tool support, and HPC unverified.")
    return int(bool(failures))
