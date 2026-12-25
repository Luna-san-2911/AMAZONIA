"""Setup hardening regression tests: no network calls or paid provider requests."""
import io
import json
from types import SimpleNamespace
import pytest

from amazonia import account_setup, onboarding, live_check, managed_clients
from amazonia.storage import Store, Blocked, write_json
from amazonia.onboarding import config_path


class Terminal(io.StringIO):
    def isatty(self):
        return True


def test_missing_existing_credential_recovers_without_changing_model(tmp_path, monkeypatch):
    monkeypatch.setattr(onboarding, "verify_runtime", lambda *a, **kw: 0)
    write_json(config_path(tmp_path), {"model": "ollama-cloud:glm-5.3-flash"})
    monkeypatch.setattr("sys.stdin", Terminal())
    monkeypatch.setattr("amazonia.providers.read_credential", lambda p: None)
    monkeypatch.setattr(onboarding, "read_credential", lambda p: None)
    monkeypatch.setattr(onboarding, "save_credential", lambda p, v: saved.append((p, v)))
    monkeypatch.setattr("getpass.getpass", lambda prompt: "new-secret")
    saved = []
    monkeypatch.setattr(account_setup, "_yes", lambda question, **kw: False)
    for name in ("obsidian", "github", "entire"):
        monkeypatch.setattr(account_setup, name,
                            lambda state, interactive=True: "skipped")
    assert account_setup.all_accounts(tmp_path) == 0
    assert saved == [("ollama-cloud", "new-secret")]
    assert onboarding.load_home(tmp_path) == "ollama-cloud:glm-5.3-flash"


def test_missing_credential_can_be_deferred(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(onboarding, "read_credential", lambda provider: None)
    monkeypatch.setattr("getpass.getpass", lambda prompt: "")
    assert not onboarding.ensure_credential("ollama-cloud")
    assert "missing" in capsys.readouterr().out


def test_optional_steps_continue_after_failure(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(onboarding, "verify_runtime", lambda *a, **kw: 0)
    monkeypatch.setattr("sys.stdin", Terminal())
    monkeypatch.setattr("amazonia.onboarding.setup", lambda state: None)
    monkeypatch.setattr(account_setup, "_yes", lambda question, **kw: False)
    monkeypatch.setattr(account_setup, "obsidian",
                        lambda *a, **k: (_ for _ in ()).throw(Blocked("vault is unavailable")))
    calls = []
    monkeypatch.setattr(account_setup, "github",
                        lambda *a, **k: calls.append("github") or "connected")
    monkeypatch.setattr(account_setup, "entire",
                        lambda *a, **k: calls.append("entire") or "skipped")
    account_setup.all_accounts(tmp_path)
    assert calls == ["github", "entire"]
    assert "vault is unavailable" in capsys.readouterr().out


def test_failed_existing_cli_prompts_for_repair(tmp_path, monkeypatch):
    monkeypatch.setattr("sys.stdin", Terminal())
    monkeypatch.setattr(account_setup, "_available", lambda name: "/broken/gh")
    monkeypatch.setattr(account_setup, "client_command", lambda state, name: None)
    monkeypatch.setattr(account_setup, "_healthy_client", lambda *a: False)
    monkeypatch.setattr(account_setup, "_yes", lambda *a, **k: True)
    attempted = []
    monkeypatch.setattr(account_setup, "install_client",
                        lambda state, name, repair=False: attempted.append((name, repair))
                        or ["/managed/gh"])
    monkeypatch.setattr(account_setup, "_run",
                        lambda argv, **kwargs: True)
    assert account_setup.github(tmp_path) == "connected"
    assert attempted == [("gh", True)]


def test_readonly_cloud_catalog_not_mistaken_for_authentication(monkeypatch):
    monkeypatch.setattr(live_check, "read_credential", lambda provider: "private")
    calls = []
    def request(url, headers, **kwargs):
        calls.append((url, kwargs.get("payload")))
        return {"models": []}
    monkeypatch.setattr(live_check, "_request", request)
    msg = live_check.verify_model("ollama-cloud:glm-5.3-flash")
    assert "does not prove API-key acceptance" in msg
    assert calls == [("https://ollama.com/api/tags", None)]


def test_inference_sends_one_bounded_request_without_logging_key(monkeypatch):
    monkeypatch.setattr(live_check, "read_credential", lambda provider: "private")
    calls = []
    def request(url, headers, **kwargs):
        calls.append((url, headers, kwargs["payload"]))
        return {"message": {"role": "assistant", "content": "OK"}}
    monkeypatch.setattr(live_check, "_request", request)
    assert "succeeded" in live_check.verify_model(
        "ollama-cloud:glm-5.3-flash", inference=True)
    assert len(calls) == 1
    assert calls[0][0] == "https://ollama.com/api/chat"
    assert calls[0][2]["options"]["num_predict"] == 1
    assert "private" not in str(calls[0][2])


@pytest.mark.parametrize("code,message", [(401, "authentication"),
                                          (429, "rate limit"),
                                          (500, "request failed")])
def test_live_http_errors_redact_provider_body(code, message, monkeypatch):
    import urllib.error
    def refuse(request, **kwargs):
        raise urllib.error.HTTPError(request.full_url, code,
                                     "SECRET DO NOT LOG", {}, None)
    monkeypatch.setattr(live_check.urllib.request, "urlopen", refuse)
    with pytest.raises(Blocked, match=message) as exc:
        live_check._request("https://ollama.com/api/chat", {"Authorization": "Bearer private"})
    assert "SECRET" not in str(exc.value)


def test_removed_check_commands_cannot_run_billed_inference(monkeypatch):
    from amazonia import cli
    for arguments in (["check"], ["check", "--live"],
                      ["check", "--live", "--inference"]):
        monkeypatch.setattr("sys.argv", ["amazonia", *arguments])
        with pytest.raises(SystemExit) as exc:
            cli.parse()
        assert exc.value.code == 2


def test_version_report_uses_installed_interpreter(monkeypatch):
    monkeypatch.setattr(onboarding, "installation_identity",
                        lambda: ("0.1.0a1", "deadbeef0000"))
    assert onboarding.installation_identity() == ("0.1.0a1", "deadbeef0000")


@pytest.mark.parametrize("platform,arch,expected", [
    ("win32", "AMD64", ("win", "amd64")),
    ("win32", "ARM64", ("win", "arm64")),
    ("linux", "x86_64", ("linux", "amd64")),
    ("linux", "aarch64", ("linux", "arm64")),
])
def test_cross_platform_install_targets(platform, arch, expected):
    assert managed_clients.platform_id(platform, arch) == expected


def test_interrupted_managed_release_recovers_verified_previous_binary(tmp_path, monkeypatch):
    """Prior executable is restored before a new release is considered."""
    monkeypatch.setattr(managed_clients, "platform_id", lambda: ("linux", "amd64"))
    target = tmp_path / "runtime" / "clients" / "gh-v2.106.0" / "gh"
    target.parent.mkdir(parents=True)
    previous = target.with_name("gh.previous")
    previous.write_bytes(b"prior-valid-binary")
    monkeypatch.setattr(managed_clients, "_verified_program",
                        lambda argv, **kwargs: argv[0] == str(previous)
                        or (argv[0] == str(target) and target.read_bytes() == b"prior-valid-binary"))
    monkeypatch.setattr(managed_clients, "_download_verified",
                        lambda *a: pytest.fail("A valid rollback must avoid downloading"))
    assert managed_clients._install_release(tmp_path, "gh") == [str(target)]
    assert target.read_bytes() == b"prior-valid-binary"
    assert not previous.exists()


def test_optional_accounts_survive_provider_configuration_error(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(onboarding, "verify_runtime", lambda *a, **kw: 0)
    monkeypatch.setattr("sys.stdin", Terminal())
    monkeypatch.setattr("amazonia.onboarding.setup",
                        lambda state: (_ for _ in ()).throw(Blocked("provider unavailable")))
    monkeypatch.setattr(account_setup, "_yes", lambda question, **kw: False)
    calls = []
    for name in ("obsidian", "github", "entire"):
        monkeypatch.setattr(account_setup, name,
                            lambda state, interactive, name=name: calls.append(name) or "skipped")
    assert account_setup.all_accounts(tmp_path) == 0
    assert calls == ["obsidian", "github", "entire"]
    assert "provider unavailable" in capsys.readouterr().out


@pytest.mark.parametrize("evolution_status", ["installed", "optional; not installed", "incomplete"])
def test_setup_offline_verification_does_not_send_model_requests(tmp_path, monkeypatch, evolution_status):
    vault = tmp_path / "vault"
    vault.mkdir()
    monkeypatch.setattr(onboarding, "installation_identity", lambda: ("0.1.0", "test"))
    monkeypatch.setattr("amazonia.installation.component_status", lambda state: {
        "Egin": "installed", "ShinkaEvolve": evolution_status,
        "Obsidian vault": str(vault), "Offline tests": "available"})
    monkeypatch.setattr("amazonia.installation.vault_path", lambda state: vault)
    monkeypatch.setattr(onboarding, "load_home", lambda *args: "ollama-local:llama3.2")
    monkeypatch.setattr(onboarding, "importlib",
                        SimpleNamespace(import_module=lambda name: object()))
    monkeypatch.setattr(onboarding.shutil, "which", lambda name: "/bin/" + name)
    monkeypatch.setattr(onboarding.subprocess, "run",
                        lambda *args, **kw: SimpleNamespace(returncode=0))
    monkeypatch.setattr(live_check, "_request",
                        lambda *args, **kw: pytest.fail("Offline setup made a network request"))
    assert onboarding.verify_runtime(tmp_path, probe_provider=False) == 0


def test_setup_connectivity_probe_is_read_only_and_never_billable(tmp_path, monkeypatch):
    vault = tmp_path / "vault"
    vault.mkdir()
    monkeypatch.setattr(onboarding, "installation_identity", lambda: ("0.1.0", "test"))
    monkeypatch.setattr("amazonia.installation.component_status", lambda state: {
        "Egin": "installed", "ShinkaEvolve": "installed",
        "Obsidian vault": str(vault), "Offline tests": "available"})
    monkeypatch.setattr("amazonia.installation.vault_path", lambda state: vault)
    monkeypatch.setattr(onboarding, "load_home",
                        lambda *args: "ollama-cloud:glm-5.3-flash")
    monkeypatch.setattr(onboarding, "read_credential", lambda provider: "configured")
    monkeypatch.setattr(onboarding, "importlib",
                        SimpleNamespace(import_module=lambda name: object()))
    monkeypatch.setattr(onboarding.shutil, "which", lambda name: "/bin/" + name)
    monkeypatch.setattr(onboarding.subprocess, "run",
                        lambda *args, **kw: SimpleNamespace(returncode=0))
    requests = []
    monkeypatch.setattr(live_check, "verify_model",
                        lambda selected, inference=False:
                        requests.append((selected, inference)) or "Catalog reached")
    assert onboarding.verify_runtime(tmp_path, probe_provider=True) == 0
    assert requests == [("ollama-cloud:glm-5.3-flash", False)]
