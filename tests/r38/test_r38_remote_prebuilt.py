"""the Remote bootstrap installs the pinned prebuilt Linux Egin sent from Home.

Home downloads and verifies the asset (egin_prebuilt), sends it over the existing SSH
channel, and the compute allocation re-hashes it against its own pin before use. No real
SSH, cluster or network: fake runners, the loopback server and a fake `--version`.
"""
import base64
import hashlib
import json
import shlex
import subprocess
import types
from pathlib import Path

import pytest

from amazonia import egin_install as installer
from amazonia import egin_prebuilt as prebuilt
from amazonia import remote_egin
from amazonia.egin_runtime import EGIN_REVISION
from amazonia.models import Resources
from amazonia.process import Result
from amazonia.remote import Host, Remote
from amazonia.storage import Store

BINARY = b"linux prebuilt egin\n" * 500
SHA = hashlib.sha256(BINARY).hexdigest()
LINUX = "x86_64-unknown-linux-gnu"
HOST = Host("cluster", "sshconfig", "/remote/amazonia", "a" * 40)
POLICY = {"partitions": {"cpu": {"cpus": 2, "memory_mb": 4000, "minutes": 30,
                                 "accounts": ["account"], "qos": ["normal"]}}}
BUNDLE = {"revision": "a" * 40, "name": "amazonia_research-0.1.0a1-py3-none-any.whl",
          "sha256": "b" * 64, "size_bytes": 1000}
RESOURCES = Resources("cpu", 1, 1000, 10, account="account", qos="normal")


@pytest.fixture
def pins(monkeypatch):
    table = {}
    monkeypatch.setattr(prebuilt, "PINS", table)
    return table


def pin(table, sha=SHA):
    table[(EGIN_REVISION, LINUX)] = {"url": "https://github.com/o/r/releases/download/t/egin",
                                     "sha256": sha}


def fake_download(monkeypatch, body=BINARY):
    calls = []

    def download(url, sha256, destination):
        calls.append(url)
        if hashlib.sha256(body).hexdigest() != sha256:
            return False
        destination.write_bytes(body)
        return True

    monkeypatch.setattr(prebuilt, "download", download)
    return calls


class FakeSSH:
    """Records argv and stdin; `uname -m` answers `machine`; the receiver acknowledges."""

    def __init__(self, machine="x86_64"):
        self.machine, self.calls = machine, []

    def __call__(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        remote = argv[-1] if isinstance(argv[-1], str) else ""
        if "uname" in remote:
            return Result(0, self.machine + "\n", "")
        if "sbatch" in remote:
            return Result(0, "12345;cluster", "")
        if "RECEIVE" in remote or "base64" in remote:
            data = base64.b64decode(kwargs["data"])
            words = remote.split()
            rel, expected, size = words[-3], words[-2], int(words[-1])
            assert hashlib.sha256(data).hexdigest() == expected and len(data) == size
            return Result(0, json.dumps({"path": HOST.root + "/" + rel.strip("'"),
                                         "sha256": expected, "size_bytes": size}), "")
        return Result(1, "", "unexpected")


def bootstrap(remote, egin=None):
    kwargs = {} if egin is None else {"egin": egin}
    remote.bootstrap(resources=RESOURCES, roots=["/science/blueberry"], policy=POLICY,
                     bundle=BUNDLE, **kwargs)
    return remote.runner.calls[-1][1]["data"]


# Home side --------------------------------------------------------------------------

def test_pin_present_home_verifies_and_transfers_and_bootstrap_installs(tmp_path, pins, monkeypatch):
    pin(pins)
    downloads = fake_download(monkeypatch)
    asset = remote_egin.home_asset(Store(tmp_path / "home"))
    assert asset["sha256"] == SHA and len(downloads) == 1
    ssh = FakeSSH()
    remote = Remote(HOST, runner=ssh)
    staged = remote_egin.stage(remote, asset)
    assert staged["sha256"] == SHA
    sent = [c for c in ssh.calls if c[1].get("data")]
    assert base64.b64decode(sent[0][1]["data"]) == BINARY
    script = bootstrap(remote, staged)
    assert "install-egin" in script and "--prebuilt " + staged["path"] + " --no-build" in script
    assert "cargo" not in script and "--reinstall" not in script
    # The Home cache is reused without another download.
    assert remote_egin.home_asset(Store(tmp_path / "home"))["sha256"] == SHA
    assert len(downloads) == 1


def test_no_pin_keeps_the_old_bootstrap_unchanged(tmp_path, pins, monkeypatch):
    downloads = fake_download(monkeypatch)
    assert remote_egin.home_asset(Store(tmp_path / "home")) is None
    assert downloads == []
    # Golden: the script cluster key handling (19de087) generated for exactly these inputs.
    golden = (Path(__file__).parent / "fixtures" / "bootstrap_script_p51.sh").read_bytes()
    assert bootstrap(Remote(HOST, runner=FakeSSH())).encode() == golden.replace(b"\r\n", b"\n")
    assert bootstrap(Remote(HOST, runner=FakeSSH()), None).encode() == golden.replace(b"\r\n", b"\n")


def test_home_refuses_a_download_that_does_not_match_the_pin(tmp_path, pins, monkeypatch):
    pin(pins, sha="c" * 64)
    fake_download(monkeypatch)
    assert remote_egin.home_asset(Store(tmp_path / "home")) is None
    assert not any(p.is_file() for p in (tmp_path / "home").rglob("egin-*"))


def test_non_x86_64_remote_gets_no_transfer(tmp_path, pins, monkeypatch):
    pin(pins)
    fake_download(monkeypatch)
    asset = remote_egin.home_asset(Store(tmp_path / "home"))
    ssh = FakeSSH(machine="aarch64")
    assert remote_egin.stage(Remote(HOST, runner=ssh), asset) is None
    assert not any(c[1].get("data") for c in ssh.calls)


def test_no_secret_reaches_argv_or_script(tmp_path, pins, monkeypatch):
    monkeypatch.setenv("AMAZONIA_EGIN_MODEL_KEY", "sk-secret-key")
    pin(pins)
    fake_download(monkeypatch)
    ssh = FakeSSH()
    remote = Remote(HOST, runner=ssh)
    script = bootstrap(remote, remote_egin.stage(remote, remote_egin.home_asset(Store(tmp_path / "h"))))
    assert "sk-secret-key" not in script
    assert all("sk-secret-key" not in " ".join(map(str, c[0])) for c in ssh.calls)


# Remote side (compute allocation) ------------------------------------------------------

@pytest.fixture
def node(tmp_path, monkeypatch, pins):
    """A Linux x86_64 node whose `--version` succeeds and whose Cargo writes CARGO."""
    builds = []
    monkeypatch.setenv("SLURM_JOB_ID", "4242")  # inside the bootstrap allocation
    monkeypatch.setattr(prebuilt, "platform_triple", lambda: LINUX)
    monkeypatch.setattr(installer.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a, 0, b"", b""))
    monkeypatch.setattr(prebuilt, "download", lambda *a: pytest.fail("the node must not download"))

    def build(store, folder, destination, env):
        builds.append(destination)
        destination.write_bytes(b"cargo")
        return installer._publish(store, destination, env)

    monkeypatch.setattr(installer, "_build", build)
    staged = tmp_path / "packages" / "egin-staged"
    staged.parent.mkdir()
    staged.write_bytes(BINARY)
    return Store(tmp_path / "state"), staged, builds


def installed(store):
    return (store.root / "runtime" / "egin" / installer._NAME).read_bytes()


def test_node_installs_the_transferred_binary_without_cargo(node, pins):
    store, staged, builds = node
    pin(pins)
    record = installer.install_egin(store, prebuilt=staged)
    assert builds == [] and record["sha256"] == SHA and installed(store) == BINARY
    assert not staged.exists()


def test_node_refuses_and_deletes_a_mismatching_binary_then_falls_back(node, pins):
    store, staged, builds = node
    pin(pins, sha="d" * 64)
    installer.install_egin(store, prebuilt=staged)
    assert len(builds) == 1 and installed(store) == b"cargo"
    assert not staged.exists()
    assert not list((store.root / "runtime" / "egin").glob(".staged-*"))


def test_node_keeps_an_already_verified_binary(node, pins):
    store, staged, builds = node
    first = installer.install_egin(store)          # no pin yet: Cargo build, verified
    pin(pins)
    again = installer.install_egin(store, prebuilt=staged)
    assert again["sha256"] == first["sha256"] and installed(store) == b"cargo"
    assert len(builds) == 1 and not staged.exists()


def test_non_x86_64_node_falls_back_to_cargo(node, pins, monkeypatch):
    store, staged, builds = node
    pin(pins)
    monkeypatch.setattr(prebuilt, "platform_triple", lambda: None)
    installer.install_egin(store, prebuilt=staged)
    assert len(builds) == 1 and not staged.exists()


def test_prebuilt_that_fails_version_is_deleted_and_cargo_used(node, pins, monkeypatch):
    store, staged, builds = node
    pin(pins)

    def run(argv, *a, **k):
        if ".staged-" in str(argv[0]):
            raise subprocess.CalledProcessError(1, argv, b"", b"GLIBC_2.34 not found")
        return subprocess.CompletedProcess(argv, 0, b"", b"")

    monkeypatch.setattr(installer.subprocess, "run", run)
    installer.install_egin(store, prebuilt=staged)
    assert len(builds) == 1 and installed(store) == b"cargo"
    assert not staged.exists()
    assert not list((store.root / "runtime" / "egin").glob(".staged-*"))


def test_truncated_acknowledgement_keeps_the_old_path(tmp_path, pins, monkeypatch):
    pin(pins)
    fake_download(monkeypatch)
    asset = remote_egin.home_asset(Store(tmp_path / "home"))

    class Truncated(FakeSSH):
        def __call__(self, argv, **kwargs):
            r = super().__call__(argv, **kwargs)
            return Result(r.code, r.stdout[:20], r.stderr) if kwargs.get("data") else r

    assert remote_egin.stage(Remote(HOST, runner=Truncated()), asset) is None


def test_fallback_line_never_builds_and_names_the_next_step():
    path = "/remote/amazonia/packages/" + "a" * 40 + "/egin-x; rm -rf ~ $(id) `id`"
    [line] = remote_egin.install_lines("/r/py thon", "/r/st ate", {"path": path})
    command, _, fallback = line.partition(" || ")
    words = shlex.split(command)
    assert words[words.index("--prebuilt") + 1] == path and words[-1] == "--no-build"
    assert words[0] == "/r/py thon" and words[words.index("--state") + 1] == "/r/st ate"
    assert shlex.split(fallback)[:2] == ["echo", remote_egin.NEXT_STEP]
    assert "cargo" not in line and "dedicated compute allocation" in remote_egin.NEXT_STEP


# Home.register_host integration ------------------------------------------------------

def _home(tmp_path, monkeypatch, ssh):
    import amazonia.bootstrap_package as package
    from amazonia.home import Home
    from tests.test_home_deployment import _bundle, _fake_runtime_dependency
    bundle = _bundle(tmp_path, HOST.revision)
    _fake_runtime_dependency(tmp_path, monkeypatch)
    monkeypatch.setattr(package, "build_bundle", lambda store, sha, **kw: bundle)
    launches = []

    class Stub(Remote):
        def __init__(self, host):
            super().__init__(host, runner=ssh)

        def stage_bundle(self, item):
            return {"path": "/x", "sha256": item["sha256"], "size_bytes": item["size_bytes"]}

        def bootstrap(self, **kwargs):
            launches.append(kwargs)
            return "777"

    home = Home(tmp_path / "home", tmp_path / "vault", remote_factory=Stub)
    resources = Resources("cpu", 1, 1000, 10, account="account", qos="normal")
    row = home.register_host(HOST, roots=["/science"], resources=resources, policy=POLICY)
    return home, row, launches


def test_register_host_stages_egin_and_passes_it_to_bootstrap(tmp_path, pins, monkeypatch):
    pin(pins)
    fake_download(monkeypatch)
    home, row, launches = _home(tmp_path, monkeypatch, FakeSSH())
    assert row["status"] == "bootstrap_submitted" and row["staged_egin"]["sha256"] == SHA
    assert launches[0]["egin"] == row["staged_egin"]


def test_register_host_survives_an_egin_staging_failure(tmp_path, pins, monkeypatch, capsys):
    pin(pins)
    fake_download(monkeypatch)

    def broken(argv, **kwargs):
        raise OSError("ssh exploded")

    home, row, launches = _home(tmp_path, monkeypatch, broken)
    assert row["status"] == "bootstrap_submitted" and "staged_egin" not in row
    assert "egin" not in launches[0] and "not staged" in capsys.readouterr().err


# Remote CLI: path checks and recorded outcome ----------------------------------------

def _configured(node):
    store, staged, builds = node
    store.put("host", "config", {"revision": "a" * 40})
    folder = store.root.parent / "packages" / ("a" * 40)
    folder.mkdir(parents=True)
    good = folder / remote_egin.NAME
    good.write_bytes(BINARY)
    return store, good, builds


def run_cli(store, path):
    args = types.SimpleNamespace(state=store.root, reinstall=False, prebuilt=path, no_build=True)
    return remote_egin.cli_install(args)


@pytest.mark.parametrize("where", ["outside", "wrong-name", "other-revision"])
def test_prebuilt_path_outside_the_staged_packages_is_refused_untouched(node, pins, where):
    store, good, builds = _configured(node)
    pin(pins)
    bad = {"outside": store.root.parent / "egin-x",
           "wrong-name": good.parent / "not-egin",
           "other-revision": store.root.parent / "packages" / ("b" * 40) / "egin-x"}[where]
    bad.parent.mkdir(parents=True, exist_ok=True)
    bad.write_bytes(BINARY)
    assert run_cli(store, bad) == 1
    assert bad.read_bytes() == BINARY and builds == []
    assert store.get("runtime", "egin_bootstrap")["status"] == "failed"


def test_cli_records_installed_and_status_reports_it(node, pins):
    store, good, builds = _configured(node)
    pin(pins)
    assert run_cli(store, good) == 0 and builds == [] and not good.exists()
    status = remote_egin.node_status(store)
    assert status["installed"] and status["sha256"] == SHA
    assert status["bootstrap"]["status"] == "installed"


def test_no_build_mismatch_reports_failure_without_cargo(node, pins, capsys):
    store, good, builds = _configured(node)
    pin(pins, sha="d" * 64)
    assert run_cli(store, good) == 1
    assert builds == [] and not good.exists()
    result = json.loads(capsys.readouterr().out)
    assert "sha256 differs" in result["reason"] and result["next_step"] == remote_egin.NEXT_STEP
    assert not remote_egin.node_status(store)["installed"]


def test_hosts_reconciles_egin_missing_and_marks_staged_consumed(tmp_path):
    from amazonia.home import Home
    failure = {"status": "failed", "reason": "Prebuilt Egin not installed: glibc", "at": 1.0}

    class Backend:
        def __init__(self, host):
            pass

        def request(self, name):
            return {"profile_observed_at": 1.0,
                    "egin": {"installed": False, "sha256": None, "bootstrap": failure}}

    home = Home(tmp_path / "state", tmp_path / "vault", remote_factory=Backend)
    host = Host("cluster", "sshconfig", "/remote/amazonia", "a" * 40,
                headquarters_id=home.headquarters["id"])
    home.store.put("hosts", "cluster", {"host": host.__dict__, "status": "ready",
                                        "staged_egin": {"path": "/p", "sha256": SHA}})
    view = home.hosts()[0]
    assert view["egin"] == "missing" and "glibc" in view["egin_reason"]
    assert view["egin_next_step"] == remote_egin.NEXT_STEP
    row = home.store.get("hosts", "cluster")
    assert row["egin"]["bootstrap"] == failure and row["staged_egin"]["consumed"] is True
    assert row["status"] == "ready"
