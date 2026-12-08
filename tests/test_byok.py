"""Generic BYOK is additive; no test calls a paid provider."""
import io
import json
import sys
from types import SimpleNamespace

import pytest

from amazonia import live_check, onboarding, providers
from amazonia.egin_runtime import model_settings
from amazonia.storage import Blocked, read_json, write_json
from amazonia.worker_models import child_model, shinka_model


class Terminal(io.StringIO):
    def isatty(self):
        return True


def route(protocol="chat-completions", url="https://gateway.example/v1", model="auto"):
    return providers.byok_selection(protocol, url, model)


@pytest.fixture
def keys(monkeypatch):
    vault = {}
    monkeypatch.setitem(sys.modules, "keyring", SimpleNamespace(
        get_password=lambda service, name: vault.get((service, name)),
        set_password=lambda service, name, value: vault.__setitem__((service, name), value)))
    for name in providers.KEYS.values():
        monkeypatch.delenv(name, raising=False)
    return vault


def test_endpoint_and_model_validation():
    selection = route(url="https://GATEWAY.example:443/v1/", model="vendor/auto:fast")
    assert selection == "byok:chat-completions:https://gateway.example/v1|vendor/auto:fast"
    assert providers.parse_model(selection) == ("byok", "vendor/auto:fast")
    assert providers.normalize_endpoint("http://127.0.0.1:8080/v1") == "http://127.0.0.1:8080/v1"
    for invalid in ("http://gateway.example/v1", "https://user:pass@gateway.example/v1",
                    "https://gateway.example/v1?key=secret", "https://gateway.example/v1#x",
                    "https://gateway.example/../v1", "https://gateway.example\\evil",
                    "https://gateway.example/v1/chat/completions", "https://gateway.example:0/v1",
                    "https://gateway.example/v1%2f", "https://gateway.example/v1\n"):
        with pytest.raises(Blocked):
            route(url=invalid)
    with pytest.raises(Blocked):
        route(protocol="unknown")
    with pytest.raises(Blocked):
        route(protocol="anthropic-messages")
    with pytest.raises(Blocked):
        route(model="https://other.example")


def test_credentials_bound_to_endpoint_and_interface(keys, monkeypatch):
    first = route()
    providers.save_credential(first, "private-gateway-key")
    assert providers.read_credential(route(model="gpt-router")) == "private-gateway-key"
    assert providers.read_credential(route(url="https://other.example/v1")) is None
    assert providers.read_credential(route(url="https://gateway.example/other")) is None
    monkeypatch.setenv("OPENAI_API_KEY", "native-key")
    assert providers.read_credential("openai") == "native-key"
    assert providers.read_credential(route(url="https://other.example/v1")) is None
    endpoint = "https://gateway.example"
    a, b = route(url=endpoint), route("anthropic-messages", endpoint)
    assert providers.credential_name(a) != providers.credential_name(b)
    monkeypatch.setenv(providers.credential_name(a), "endpoint-env-key")
    assert providers.read_credential(a) == "endpoint-env-key"
    assert providers.read_credential(b) is None


@pytest.mark.parametrize("alias", ["auto", "gpt-6", "claude-sonnet", "vendor/model"])
def test_egin_preserves_model_alias_and_explicit_chat_protocol(keys, alias):
    selected = route(model=alias)
    providers.save_credential(selected, "test-secret")
    config, env = model_settings(selected)
    assert config["model"] == alias
    assert config["provider"] == "gateway"
    assert config["base_url"] == "https://gateway.example/v1"
    assert config["tool_style"] == "external" and config["web"] == "off"
    assert "test-secret" not in json.dumps(config)
    assert env == {"AMAZONIA_EGIN_MODEL_KEY": "test-secret"}


def test_anthropic_messages_transport_and_worker_credentials(keys):
    selected = route("anthropic-messages", "https://gateway.example/anthropic")
    providers.save_credential(selected, "messages-key")
    config, env = model_settings(selected)
    assert config["provider"] == "anthropic"
    assert config["base_url"] == "https://gateway.example/anthropic"
    assert config["model"] == "auto"
    assert env == {"AMAZONIA_EGIN_MODEL_KEY": "messages-key"}
    assert child_model(selected) == ("byok", "auto", {
        providers.credential_name(selected): "messages-key"})
    with pytest.raises(Blocked, match="separately certified"):
        shinka_model(selected)


def test_setup_adds_byok_without_changing_existing_keys(tmp_path, monkeypatch, keys, capsys):
    monkeypatch.setattr("sys.stdin", Terminal())
    monkeypatch.delenv("AMAZONIA_MODEL", raising=False)
    path = onboarding.config_path(tmp_path)
    write_json(path, {"model": "ollama-cloud:glm-5.3-flash"})
    providers.save_credential("ollama-cloud", "old-secret")
    answers = iter(["byok", "https://gateway.example/v1", "", "auto", "y"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    monkeypatch.setattr("getpass.getpass", lambda _: "new-secret")
    assert onboarding.setup(tmp_path) == 0
    selected = route()
    assert read_json(path) == {"model": selected}
    assert "new-secret" not in path.read_text()
    assert "new-secret" not in capsys.readouterr().out
    assert providers.read_credential("ollama-cloud") == "old-secret"
    assert onboarding.load_home(tmp_path) == selected
    assert onboarding.switch_model(tmp_path, "vendor/auto:fast") == 0
    assert read_json(path) == {"model": route(model="vendor/auto:fast")}
    assert onboarding.switch_model(tmp_path, "ollama-cloud:glm-5.3-flash") == 0
    assert read_json(path) == {"model": "ollama-cloud:glm-5.3-flash"}
    assert providers.read_credential(selected) == "new-secret"


def test_cancelled_endpoint_setup_preserves_prior_default(tmp_path, monkeypatch, keys):
    monkeypatch.setattr("sys.stdin", Terminal())
    path = onboarding.config_path(tmp_path)
    old = {"model": "ollama-local:llama3.2"}
    write_json(path, old)
    answers = iter(["byok", "https://gateway.example/v1", "", "auto", "n"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    monkeypatch.setattr("getpass.getpass", lambda _: pytest.fail("Key requested before authorization"))
    with pytest.raises(Blocked, match="not authorized"):
        onboarding.setup(tmp_path)
    assert read_json(path) == old and not keys


@pytest.mark.parametrize("protocol,url,suffix,header", [
    ("chat-completions", "https://gateway.example/v1", "/models", "Authorization"),
    ("anthropic-messages", "https://gateway.example", "/v1/models", "x-api-key"),
])
def test_setup_probes_only_selected_endpoint_without_inference(keys, monkeypatch, protocol, url, suffix, header):
    selected = route(protocol, url)
    providers.save_credential(selected, "probe-key")
    calls = []

    def request(endpoint, headers, **kwargs):
        calls.append((endpoint, headers, kwargs))
        return {"data": []}

    monkeypatch.setattr(live_check, "_request", request)
    assert "not yet verified" in live_check.verify_model(selected)
    assert calls[0][0] == url + suffix
    assert "probe-key" in calls[0][1][header]
    assert calls[0][2].get("payload") is None and calls[0][2]["no_redirect"]
    assert len(calls) == 1


def test_missing_endpoint_key_does_not_fall_back_to_native_provider(keys, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "wrong-key")
    with pytest.raises(Blocked, match="AMAZONIA_BYOK_"):
        model_settings(route())


def test_byok_model_selection_cannot_change_endpoint_without_credential(tmp_path, keys, monkeypatch):
    monkeypatch.delenv("AMAZONIA_MODEL", raising=False)
    first = route()
    providers.save_credential(first, "first-key")
    path = onboarding.config_path(tmp_path)
    write_json(path, {"model": first})
    with pytest.raises(Blocked, match="Configure credentials"):
        onboarding.switch_model(tmp_path, route(url="https://other.example/v1"))
    assert read_json(path) == {"model": first}


def test_probe_does_not_follow_redirects(monkeypatch):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    paths = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            paths.append(self.path)
            self.send_response(302)
            self.send_header("Location", "/not-authorized")
            self.end_headers()

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            selected = route(url=f"http://127.0.0.1:{server.server_port}/v1")
            monkeypatch.setenv(providers.credential_name(selected), "local-test-key")
            with pytest.raises(Blocked, match="HTTP 302"):
                live_check.verify_model(selected)
            assert paths == ["/v1/models"]
        finally:
            server.shutdown()
            worker.join(timeout=2)
