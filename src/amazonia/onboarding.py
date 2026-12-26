"""Home model setup and internal readiness checks (no billable inference)."""
from __future__ import annotations

import getpass
import importlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

from .providers import (KEYS, PROVIDERS, available_models, parse_model,
                        read_credential, save_credential, byok_route, byok_selection,
                        credential_name, credential_scope, gateway_base)
from .storage import read_json, write_json, Blocked

def config_path(state):
    return Path(state).expanduser() / "home-config.json"

def configured_model(state, model=None):
    """The selected model, without reading credentials (also run in preflight)."""
    cfg = read_json(config_path(state), {})
    return model or os.environ.get("AMAZONIA_MODEL") or cfg.get("model")


def load_home(state, model=None):
    selected = configured_model(state, model)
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
    key = credential_name(provider)
    if not key:
        return True
    existing = read_credential(provider)
    if existing:
        from .providers import credential_source
        source = credential_source(provider)
        print(f"{key} already configured via {source}; the value is hidden.")
        if source != "operating system credential vault":
            print("To change this key, update the " + source + " outside AMAZONIA.")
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
    print("Providers: " + ", ".join(PROVIDERS))
    print("BYOK works with standard gateways; type byok-anthropic for an Anthropic-only endpoint.")
    selection = input("Provider: ").strip()
    if not selection:
        raise Blocked("Choose a provider: " + ", ".join(PROVIDERS))
    if selection == "byok-anthropic":
        return _setup_byok(path, old, protocol="anthropic-messages")
    if ":" in selection:
        provider, specified_name = parse_model(selection)
    else:
        provider = selection
        if provider not in PROVIDERS:
            raise Blocked("Unsupported provider. Choose: " + ", ".join(PROVIDERS))
        specified_name = ""
    if provider == "byok":
        return _setup_byok(path, old, selection if specified_name else "")
    if not ensure_credential(provider):
        raise Blocked(f"{KEYS[provider]} missing; model selection was not changed.")
    previous = specified_name or (current_name if provider == current_provider else "")
    name = specified_name or choose_model(provider, previous)
    selected = provider + ":" + name
    parse_model(selected)
    write_json(path, {"model": selected})
    print(f"Default model saved: {selected}")
    print("Credentials are configured; guided setup will verify runtime and read-only connectivity.")
    return 0

def _setup_byok(path, old, supplied="", *, protocol="chat-completions"):
    """Use the standard gateway workflow; advanced interface is opt-in."""
    previous = byok_route(old) if old.startswith("byok:") else None
    if supplied:
        route = byok_route(supplied)
        selected = supplied
    else:
        prior_url = previous.base_url if previous and previous.protocol == protocol else ""
        url = input(f"API base URL [{prior_url}]: ").strip() or prior_url
        # A temporary identifier scopes only credentials and the optional
        # catalog GET; it is never sent as a model or committed to config.
        selected = byok_selection(protocol, gateway_base(url, protocol), "catalog")
        route = byok_route(selected)
    print(f"BYOK endpoint: {route.base_url} ({route.protocol})")
    print("Only use an endpoint trusted to receive your API key and research prompts.")
    if input("Authorize this endpoint? [y/N]: ").strip().lower() not in {"y", "yes"}:
        raise Blocked("BYOK endpoint not authorized; model selection was not changed")
    if not ensure_credential(selected):
        raise Blocked("BYOK API key missing; model selection was not changed")
    if not supplied:
        prior_model = (previous.model if previous and previous.protocol == route.protocol
                       and previous.base_url == route.base_url else "")
        model = _choose_byok_model(selected, prior_model)
        selected = byok_selection(route.protocol, route.base_url, model)
    write_json(path, {"model": selected})
    print(f"Default model saved: {selected}")
    print("Credentials are configured; setup will probe connectivity without inference.")
    return 0


def _choose_byok_model(selected, previous=""):
    """Discover once, present actual gateway IDs, and allow manual entry."""
    from .live_check import byok_catalog
    models = []
    try:
        models = byok_catalog(selected)
    except Blocked as exc:
        print("Model catalog unavailable: " + str(exc))
    # Surface conventional auto-router IDs when the gateway actually lists
    # them. Never synthesize an alias or select a routing model implicitly.
    models.sort(key=lambda name: (name.rsplit("/", 1)[-1].casefold()
                                  not in {"auto", "auto-code"}, name))
    page_size = 25
    page = 0
    if models:
        print("Available models:")
    else:
        print("Enter an exact provider model ID or documented routing alias.")
    while True:
        start = page * page_size
        end = min(start + page_size, len(models))
        for index in range(start, end):
            print(f"  {index + 1:2d}. {models[index]}")
        if end < len(models):
            print(f"Showing {start + 1}-{end} of {len(models)}; type ? for more.")
        model = input(f"Model ID, routing alias or list number [{previous}]: ").strip() or previous
        if model == "?":
            if end < len(models):
                page += 1
            elif models:
                print("End of catalog; returning to the first page.")
                page = 0
            else:
                print("No catalog available; enter an exact model ID.")
            continue
        if model.isdigit() and 1 <= int(model) <= len(models):
            return models[int(model) - 1]
        return model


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
        if provider == "byok":
            route = byok_route(old)
            selected = byok_selection(route.protocol, route.base_url, selected)
        else:
            selected = provider + ":" + selected
    provider, _ = parse_model(selected)
    scope = credential_scope(selected)
    key = credential_name(scope)
    if key and not read_credential(scope):
        # Legacy Unix credential files apply only to the built-in providers.
        if provider == "byok" or not (config_path(state).parent / (key + ".secret")).exists():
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


def verify_runtime(state, *, probe_provider=True) -> int:
    """Verify runtime readiness as part of setup, never as an extra CLI command.

    Tests installed components, credentials, imports and package compatibility.
    A bounded provider probe is read-only and optional; it never calls a model,
    spends inference credits, enables synchronization, or exports transcripts.
    A network outage is reported as uncertainty, not as proof of bad credentials.
    """
    version, revision = installation_identity()
    print("INFO  AMAZONIA version: " + version + " (source " + revision + ")")
    print("INFO  Python: " + sys.executable)
    failures = []

    def outcome(label, ready, detail=""):
        print(("PASS  " if ready else "FAIL  ") + label
              + (": " + detail if detail else ""))
        if not ready:
            failures.append(label)

    selected = None
    provider = None
    credentials_ready = False
    try:
        selected = load_home(state)
        if selected:
            provider, _ = parse_model(selected)
    except (Blocked, ValueError) as exc:
        print("FAIL  Model selection: " + str(exc))
        failures.append("model")
    if provider is None:
        if not selected:
            outcome("AI provider", False, "choose a model in guided setup")
    else:
        outcome("AI provider", True, selected)

    requirements = ["amazonia.egin_runtime", "amazonia.core_tools", "paramiko", "keyring"]
    for module in requirements:
        try:
            importlib.import_module(module)
            outcome("Python dependency " + module, True)
        except (ImportError, OSError) as exc:
            outcome("Python dependency " + module, False, type(exc).__name__)

    if provider:
        scope = credential_scope(selected)
        key = credential_name(scope)
        if key is None:
            credentials_ready = True
            print("PASS  Local Ollama: no API key required")
        else:
            # Never display secret values, even in debugging output.
            legacy = config_path(state).parent / (key + ".secret")
            credentials_ready = bool(read_credential(scope) or
                                     (provider != "byok" and legacy.is_file()))
            outcome("Model credentials", credentials_ready,
                    "configured, not authenticated" if credentials_ready
                    else "missing; re-run guided setup")

    outcome("Git executable", shutil.which("git") is not None,
            "needed for isolated development work")
    if shutil.which("ssh"):
        print("PASS  SSH executable")
    else:
        print("INFO  SSH executable not found; HPC connection is unavailable until configured")

    try:
        completed = subprocess.run([sys.executable, "-m", "pip", "check"],
                                   capture_output=True, text=True,
                                   timeout=60, check=False)
        pip_ready = completed.returncode == 0
    except (OSError, subprocess.SubprocessError):
        pip_ready = False
    outcome("Python package compatibility", pip_ready)

    from .installation import component_status, vault_path
    statuses = component_status(state)
    status = statuses.get("Egin", "missing")
    outcome("Egin", status == "installed", status)
    print("INFO  Optional ShinkaEvolve: " + statuses.get("ShinkaEvolve", "not checked"))
    vault = vault_path(state)
    outcome("Obsidian local vault", vault.is_dir(), str(vault))
    print("INFO  Isolated offline tests: " + statuses.get("Offline tests", "not checked"))
    print("INFO  Egin traces remain local; Obsidian Sync is opt-in.")

    if provider and credentials_ready and probe_provider:
        from .live_check import verify_model
        try:
            result = verify_model(selected, inference=False)
            print("INFO  Provider connectivity: " + result)
        except (Blocked, ValueError) as exc:
            print("WARN  Provider connectivity not verified: " + str(exc))
            print("      Local configuration is preserved; retry setup when connectivity returns.")
    elif provider:
        print("INFO  Provider connectivity not tested.")

    if failures:
        print("FAIL  Setup verification: " + ", ".join(failures))
        return 1
    print("PASS  AMAZONIA runtime ready. No billable model inference was sent.")
    return 0
