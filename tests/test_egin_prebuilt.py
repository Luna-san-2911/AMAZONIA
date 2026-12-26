"""P4.5: hash-pinned prebuilt Egin with a Cargo fallback; no real network."""
import hashlib
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest

from amazonia import egin_install as installer
from amazonia import egin_prebuilt as prebuilt
from amazonia.egin_runtime import EGIN_REVISION
from amazonia.storage import Store, checksum

BINARY = b"prebuilt egin bytes\n" * 1000
CARGO = b"cargo egin bytes\n"
NAME = "egin.exe" if installer.os.name == "nt" else "egin"


@pytest.fixture
def server():
    state = {"body": BINARY, "status": 200, "hits": 0, "cut": False}

    class Assets(BaseHTTPRequestHandler):
        def do_GET(self):
            state["hits"] += 1
            self.send_response(state["status"])
            self.send_header("Content-Length", str(len(state["body"])))
            self.end_headers()
            body = state["body"][:len(state["body"]) // 2] if state["cut"] else state["body"]
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Assets) as httpd:
        Thread(target=httpd.serve_forever, daemon=True).start()
        state["url"] = "http://127.0.0.1:%d/egin" % httpd.server_address[1]
        yield state
        httpd.shutdown()


@pytest.fixture
def env(tmp_path, monkeypatch, server):
    """Loopback URLs allowed, `--version` succeeds, Cargo writes CARGO bytes."""
    builds = []
    monkeypatch.setattr(prebuilt, "check_url", lambda url: None)
    monkeypatch.setattr(prebuilt, "platform_triple", lambda: "test-triple")
    monkeypatch.setattr(installer.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a, 0, b"", b""))

    def build(store, folder, destination, env):
        builds.append(destination)
        destination.write_bytes(CARGO)
        return installer._publish(store, destination, env)

    monkeypatch.setattr(installer, "_build", build)
    pins = {}
    monkeypatch.setattr(prebuilt, "PINS", pins)
    return Store(tmp_path / "state"), pins, builds


def pin(pins, server, sha=None):
    pins[(EGIN_REVISION, "test-triple")] = {
        "url": server["url"], "sha256": sha or hashlib.sha256(BINARY).hexdigest()}


def folder(store):
    return store.root / "runtime" / "egin"


def test_matching_sha_installs_prebuilt_without_cargo(env, server):
    store, pins, builds = env
    pin(pins, server)
    record = installer.install_egin(store)
    assert builds == [] and server["hits"] == 1
    assert (folder(store) / NAME).read_bytes() == BINARY
    assert record["sha256"] == hashlib.sha256(BINARY).hexdigest()
    assert store.get("runtime", "egin")["sha256"] == record["sha256"]


def test_mismatch_is_deleted_and_falls_back_to_cargo(env, server):
    store, pins, builds = env
    pin(pins, server, sha="0" * 64)
    record = installer.install_egin(store)
    assert len(builds) == 1 and server["hits"] == 1
    assert (folder(store) / NAME).read_bytes() == CARGO
    assert record["sha256"] == hashlib.sha256(CARGO).hexdigest()
    assert [p.name for p in folder(store).iterdir()] == [NAME]


def test_missing_entry_uses_cargo_without_download(env, server):
    store, _, builds = env
    installer.install_egin(store)
    assert len(builds) == 1 and server["hits"] == 0


def test_unknown_platform_uses_cargo(env, server, monkeypatch):
    store, pins, builds = env
    pin(pins, server)
    monkeypatch.setattr(prebuilt, "platform_triple", lambda: None)
    installer.install_egin(store)
    assert len(builds) == 1 and server["hits"] == 0


def test_verified_install_is_kept_even_when_a_prebuilt_is_pinned(env, server, capsys):
    store, pins, builds = env
    first = installer.install_egin(store)  # Cargo
    pin(pins, server)
    again = installer.install_egin(store)
    assert again["sha256"] == first["sha256"] and server["hits"] == 0 and len(builds) == 1
    assert (folder(store) / NAME).read_bytes() == CARGO
    assert "Warning" not in capsys.readouterr().err


def test_explicit_reinstall_replaces_and_warns_about_stranded_chats(env, server, capsys):
    store, pins, builds = env
    first = installer.install_egin(store)
    pin(pins, server)
    record = installer.install_egin(store, reinstall=True)
    assert record["sha256"] == hashlib.sha256(BINARY).hexdigest()
    assert record["replaced_sha256"] == first["sha256"]
    captured = capsys.readouterr()
    out = captured.err
    assert captured.out == ""
    assert "Warning: the Egin binary digest changed" in out and "archive" in out


@pytest.mark.parametrize("failure", ["status", "cut"])
def test_failed_download_leaves_no_partial_file(env, server, failure):
    store, pins, builds = env
    pin(pins, server)
    if failure == "status":
        server["status"] = 404
    else:
        server["cut"] = True
    folder(store).mkdir(parents=True)
    destination = folder(store) / NAME
    try:  # a 404 raises; a truncated body fails the digest
        installed = prebuilt.download(server["url"], pins[(EGIN_REVISION, "test-triple")]["sha256"],
                                      destination)
    except Exception:
        installed = False
    assert installed is False
    assert list(folder(store).iterdir()) == []
    installer.install_egin(store)  # and install falls back to Cargo
    assert len(builds) == 1 and destination.read_bytes() == CARGO


def test_non_running_prebuilt_is_removed_and_cargo_used(env, server, monkeypatch):
    store, pins, builds = env
    pin(pins, server)
    calls = []

    def run(argv, **kwargs):
        calls.append(argv)
        if len(calls) == 1:
            raise subprocess.CalledProcessError(1, argv)
        return subprocess.CompletedProcess(argv, 0, b"", b"")

    monkeypatch.setattr(installer.subprocess, "run", run)
    installer.install_egin(store)
    assert len(builds) == 1 and checksum(folder(store) / NAME) == hashlib.sha256(CARGO).hexdigest()


@pytest.mark.parametrize("url", [
    "http://github.com/o/r/releases/download/t/egin",
    "https://example.com/egin",
    "https://github.com.evil.test/egin",
    "https://github.com:8443/egin",
    "file:///etc/passwd",
])
def test_non_https_or_off_host_urls_are_refused(url):
    with pytest.raises(ValueError):
        prebuilt.check_url(url)


def test_github_release_hosts_are_allowed():
    prebuilt.check_url("https://github.com/o/r/releases/download/t/egin")
    prebuilt.check_url("https://objects.githubusercontent.com/x")
    prebuilt.check_url("https://release-assets.githubusercontent.com/x")


def test_refused_url_falls_back_to_cargo(tmp_path, monkeypatch):
    builds = []
    monkeypatch.setattr(prebuilt, "platform_triple", lambda: "test-triple")
    monkeypatch.setattr(prebuilt, "PINS", {(EGIN_REVISION, "test-triple"): {
        "url": "http://127.0.0.1:1/egin", "sha256": "a" * 64}})
    monkeypatch.setattr(installer, "_build", lambda *a: builds.append(a) or {"sha256": "b" * 64})
    installer.install_egin(Store(tmp_path))
    assert len(builds) == 1


def test_redirect_to_another_host_is_refused():
    handler = prebuilt._CheckedRedirects()
    with pytest.raises(ValueError):
        handler.redirect_request(None, None, 302, "Found", {}, "https://evil.test/egin")


def test_shipped_table_is_well_formed():
    for (revision, triple), entry in prebuilt.PINS.items():
        assert revision == EGIN_REVISION and triple
        prebuilt.check_url(entry["url"])
        assert len(entry["sha256"]) == 64 and set(entry["sha256"]) <= set("0123456789abcdef")


def test_pin_script_renders_a_table_the_module_reads(tmp_path):
    import importlib.util
    import re
    spec = importlib.util.spec_from_file_location(
        "pin_egin_binaries", installer.Path(__file__).parents[1] / "scripts" / "pin_egin_binaries.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    assert script.revision() == EGIN_REVISION
    rev = EGIN_REVISION
    for triple in script.TRIPLES:
        name = "egin-%s-%s%s" % (rev[:12], triple, ".exe" if "windows" in triple else "")
        (tmp_path / name).write_bytes(triple.encode())
        (tmp_path / (name + ".sha256")).write_text(
            hashlib.sha256(triple.encode()).hexdigest() + "  " + name)
    verified = []
    script.subprocess = type("S", (), {"run": staticmethod(lambda argv, **k: verified.append(argv))})
    pins = script.table("o/r", "v1", tmp_path, rev)
    assert [argv[:3] for argv in verified] == [["gh", "attestation", "verify"]] * 2
    assert all("--repo" in argv and "o/r" in argv for argv in verified)
    source = installer.Path(prebuilt.__file__).read_text(encoding="utf-8")
    assert len(script.BLOCK.findall(source)) == 1
    namespace = {}
    exec(re.sub(r"^#.*\n", "", script.render(pins), flags=re.M), namespace)
    assert namespace["PINS"] == pins and len(pins) == 2
    for entry in pins.values():
        prebuilt.check_url(entry["url"])


def test_reinstall_with_non_running_prebuilt_and_no_cargo_keeps_old_binary(env, server, monkeypatch):
    store, pins, builds = env
    installer.install_egin(store)  # Cargo bytes, verified
    pin(pins, server)

    def run(argv, **kwargs):
        if ".staged-" in str(argv[0]):
            raise subprocess.CalledProcessError(1, argv)
        return subprocess.CompletedProcess(argv, 0, b"", b"")

    def no_cargo(*args):
        raise installer.Blocked("Egin installation requires Git and a current Rust/Cargo toolchain")

    monkeypatch.setattr(installer.subprocess, "run", run)
    monkeypatch.setattr(installer, "_build", no_cargo)
    with pytest.raises(installer.Blocked):
        installer.install_egin(store, reinstall=True)
    assert server["hits"] == 1
    assert (folder(store) / NAME).read_bytes() == CARGO
    assert [p.name for p in folder(store).iterdir()] == [NAME]
    assert store.get("runtime", "egin")["sha256"] == hashlib.sha256(CARGO).hexdigest()


def test_size_cap_refuses_and_leaves_no_file(env, server, monkeypatch):
    store, pins, builds = env
    pin(pins, server)
    monkeypatch.setattr(prebuilt, "MAX_BYTES", len(BINARY) - 1)
    installer.install_egin(store)
    assert server["hits"] == 1 and len(builds) == 1
    assert [p.name for p in folder(store).iterdir()] == [NAME]
    assert (folder(store) / NAME).read_bytes() == CARGO


def test_recorded_sha_equals_pinned_sha(env, server):
    store, pins, builds = env
    pin(pins, server)
    installer.install_egin(store)
    pinned_sha = pins[(EGIN_REVISION, "test-triple")]["sha256"]
    assert store.get("runtime", "egin")["sha256"] == pinned_sha
    assert checksum(folder(store) / NAME) == pinned_sha


def test_publish_refuses_a_digest_other_than_the_pin(env, tmp_path):
    store = env[0]
    path = tmp_path / NAME
    path.write_bytes(CARGO)
    with pytest.raises(installer.Blocked):
        installer._publish(store, path, {}, expected="0" * 64)
    assert store.get("runtime", "egin") is None
