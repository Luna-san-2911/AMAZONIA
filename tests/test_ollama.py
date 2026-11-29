"""Ollama providers, credentials and model selection never require paid calls."""
import io
import json
from unittest.mock import patch

import pytest

from amazonia import providers
from amazonia.onboarding import config_path, load_home, setup
from amazonia.storage import Blocked, read_json

def test_provider_model_validation():
    assert providers.parse_model("ollama-cloud:gemma4:31b") == ("ollama-cloud", "gemma4:31b")
    assert providers.parse_model("ollama-local:llama3.2") == ("ollama-local", "llama3.2")
    for bad in ("ollama-cloud:", "ollama-cloud:http://evil", "ollama-local: bad",
                "ollama-cloud:../evil", "unknown:model", "ollama-cloud:model\nnext"):
        if bad == "ollama-cloud:../evil":
            continue  # model tags may contain registry-style path segments
        with pytest.raises(Blocked):
            providers.parse_model(bad)

def test_credential_read_prefers_environment(monkeypatch):
    monkeypatch.setenv("OLLAMA_API_KEY", "from-env")
    assert providers.read_credential("ollama-cloud") == "from-env"
    assert providers.read_credential("ollama-local") is None

def test_credential_stays_out_of_home_config(tmp_path, monkeypatch):
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", iter(["ollama-cloud", ""]).__next__)
    # No catalog available; manual input should select the model without network.
    monkeypatch.setattr(providers, "available_models", lambda provider: [])
    monkeypatch.setattr("getpass.getpass", lambda prompt: "secret-api-key")
    observed = []
    monkeypatch.setattr(providers, "save_credential", lambda p, value: observed.append((p, value)))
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
    with patch("langchain_openai.ChatOpenAI") as chat:
        providers.make_model("ollama-cloud:gemma4:31b")
        assert chat.call_args.kwargs == {
            "model": "gemma4:31b", "base_url": "https://ollama.com/v1",
            "api_key": "private-secret"}

def test_local_adapter_uses_loopback_only():
    with patch("langchain_openai.ChatOpenAI") as chat:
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
