"""Ollama providers, credentials and model selection never require paid calls."""
import io
import json
from unittest.mock import patch, Mock
from types import SimpleNamespace

import pytest

from amazonia import providers
from amazonia.onboarding import config_path, load_home, setup
from amazonia.storage import Blocked, read_json

def test_provider_model_validation():
    assert providers.parse_model("ollama-cloud:gemma4:31b") == ("ollama-cloud", "gemma4:31b")
    assert providers.parse_model("ollama-local:llama3.2") == ("ollama-local", "llama3.2")
    for bad in ("ollama-cloud:", "ollama-cloud:http://evil", "ollama-local: bad",
                "unknown:model", "ollama-cloud:model\nnext"):
        with pytest.raises(Blocked):
            providers.parse_model(bad)

def test_credential_read_prefers_environment(monkeypatch):
    monkeypatch.setenv("OLLAMA_API_KEY", "from-env")
    assert providers.read_credential("ollama-cloud") == "from-env"
    assert providers.read_credential("ollama-local") is None

def test_credential_stays_out_of_home_config(tmp_path, monkeypatch):
    class Interactive(io.StringIO):
        def isatty(self): return True
    monkeypatch.setattr("sys.stdin", Interactive())
    # No catalog available; manual input should select the model without network.
    monkeypatch.setattr("amazonia.onboarding.available_models", lambda provider: [])
    monkeypatch.setattr("amazonia.onboarding.read_credential", lambda provider: None)
    monkeypatch.setattr("getpass.getpass", lambda prompt: "secret-api-key")
    observed = []
    monkeypatch.setattr("amazonia.onboarding.save_credential", lambda p, value: observed.append((p, value)))
    inputs = iter(["ollama-cloud", "gemma4:31b"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(inputs))
    assert setup(tmp_path) == 0
    assert observed == [("ollama-cloud", "secret-api-key")]
    assert read_json(config_path(tmp_path)) == {"model": "ollama-cloud:gemma4:31b"}
    assert "secret-api-key" not in config_path(tmp_path).read_text()

def test_load_home_local_needs_no_key(tmp_path, monkeypatch):
    from amazonia.storage import write_json
    write_json(config_path(tmp_path), {"model": "ollama-local:llama3.2"})
    monkeypatch.delenv("OLLAMA_API_KEY", raising=False)
    assert load_home(tmp_path) == "ollama-local:llama3.2"

def test_model_adapter_uses_cloud_endpoint_and_real_key(monkeypatch):
    monkeypatch.setenv("OLLAMA_API_KEY", "private-secret")
    chat = Mock()
    monkeypatch.setitem(__import__("sys").modules, "langchain_openai", SimpleNamespace(ChatOpenAI=chat))
    providers.make_model("ollama-cloud:gemma4:31b")
    assert chat.call_args.kwargs == {
            "model": "gemma4:31b", "base_url": "https://ollama.com/v1",
            "api_key": "private-secret"}

def test_local_adapter_uses_loopback_only(monkeypatch):
    chat = Mock()
    monkeypatch.setitem(__import__("sys").modules, "langchain_openai", SimpleNamespace(ChatOpenAI=chat))
    providers.make_model("ollama-local:llama3.2")
    assert chat.call_args.kwargs["base_url"] == "http://localhost:11434/v1"
    assert chat.call_args.kwargs["api_key"] == "ollama-local"

def test_list_models_has_fixed_catalog_url(monkeypatch):
    urls = []
    class Response:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def read(self, n): return json.dumps({"models":[{"name":"gemma4:31b"},
                                                     {"name":"gpt-oss:120b"}]}).encode()
    def mocked(request, timeout):
        urls.append(request.full_url)
        return Response()
    monkeypatch.setattr(providers.urllib.request, "urlopen", mocked)
    assert providers.available_models("ollama-cloud") == ["gemma4:31b", "gpt-oss:120b"]
    assert urls == ["https://ollama.com/api/tags"]

def test_missing_cloud_key_blocks_before_network(monkeypatch):
    monkeypatch.delenv("OLLAMA_API_KEY", raising=False)
    monkeypatch.setattr(providers, "read_credential", lambda *_: None)
    with pytest.raises(Blocked, match="OLLAMA_API_KEY"):
        providers.make_model("ollama-cloud:gemma4:31b")


def test_switch_cloud_model_keeps_provider_and_file_secret_free(tmp_path, monkeypatch):
    from amazonia.onboarding import switch_model
    from amazonia.storage import write_json
    write_json(config_path(tmp_path), {"model": "ollama-cloud:gemma4:31b"})
    monkeypatch.setenv("OLLAMA_API_KEY", "secret")
    assert switch_model(tmp_path, "gpt-oss:120b") == 0
    assert read_json(config_path(tmp_path)) == {"model": "ollama-cloud:gpt-oss:120b"}
    assert "secret" not in config_path(tmp_path).read_text()

def test_ollama_setup_verification_local_is_offline(tmp_path, monkeypatch, capsys):
    from amazonia.storage import write_json
    from amazonia.onboarding import verify_runtime
    write_json(config_path(tmp_path), {"model": "ollama-local:llama3.2"})
    monkeypatch.setenv("OLLAMA_API_KEY", "")
    import amazonia.onboarding as onboarding
    monkeypatch.setattr(onboarding, "importlib", SimpleNamespace(import_module=lambda name: object()))
    monkeypatch.setattr("amazonia.onboarding.shutil.which", lambda name: "/usr/bin/" + name)
    class Result:
        returncode = 0
    monkeypatch.setattr("amazonia.onboarding.subprocess.run", lambda *args, **kw: Result())
    monkeypatch.setattr("amazonia.installation.component_status",
                        lambda state: {"Pi": "installed", "ShinkaEvolve": "installed",
                                       "Obsidian vault": str(tmp_path)})
    monkeypatch.setattr("amazonia.installation.vault_path", lambda state: tmp_path)
    assert verify_runtime(tmp_path, probe_provider=False) == 0
    assert "no API key required" in capsys.readouterr().out

def test_existing_provider_adapter_uses_keyring_for_api_key(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(providers, "read_credential", lambda name: "credential" if name == "openai" else None)
    chat = Mock()
    monkeypatch.setitem(__import__("sys").modules, "langchain_openai", SimpleNamespace(ChatOpenAI=chat))
    providers.make_model("openai:gpt-4o-mini")
    assert chat.call_args.kwargs == {"model": "gpt-4o-mini", "api_key": "credential"}

def test_unknown_provider_or_missing_local_models_fails_cleanly(tmp_path, monkeypatch):
    from amazonia.onboarding import model_list
    with pytest.raises(Blocked):
        model_list(tmp_path, "evil")

def test_setup_uses_neutral_provider_prompt(tmp_path, monkeypatch):
    class Interactive(io.StringIO):
        def isatty(self): return True
    monkeypatch.setattr("sys.stdin", Interactive())
    from amazonia.storage import write_json
    write_json(config_path(tmp_path), {"model": "openai:gpt-4o-mini"})
    prompts = []
    def fake_input(prompt):
        prompts.append(prompt)
        return ["ollama-local", "llama3.2"][len(prompts)-1]
    monkeypatch.setattr("builtins.input", fake_input)
    monkeypatch.setattr("amazonia.onboarding.available_models", lambda provider: [])
    assert setup(tmp_path) == 0
    assert prompts[0] == "Provider: "
    assert read_json(config_path(tmp_path)) == {"model": "ollama-local:llama3.2"}


def test_setup_blank_provider_never_defaults_to_openai(tmp_path, monkeypatch):
    class Interactive(io.StringIO):
        def isatty(self): return True
    monkeypatch.setattr("sys.stdin", Interactive())
    monkeypatch.setattr("builtins.input", lambda prompt: "")
    with pytest.raises(Blocked, match="Choose a provider"):
        setup(tmp_path)
    assert not config_path(tmp_path).exists()
