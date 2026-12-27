"""R38 P5.5: run_experiment is off on a cluster Remote unless an operator configured an
Apptainer wrapper at the login-node terminal and its isolation probe passed. No real
Apptainer runs here: the wrapper is a fixture file, file modes come from a stat seam
(except in the POSIX-only real-mode test) and the process runner is recorded.
"""
import hashlib
import io
import os
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

from amazonia import cluster_sandbox, managed_code, remote_login
from amazonia import project_worker as worker
from amazonia.process import Result
from amazonia.remote_config import is_remote
from amazonia.storage import Blocked, Store

SECRET = "sk-p55-canary-secret"
IMAGE = b"sif-image-bytes"
SHA = hashlib.sha256(IMAGE).hexdigest()
NETDEV = ("Inter-|   Receive                |  Transmit\n"
          " face |bytes    packets errs drop|bytes    packets\n"
          "    lo:       0       0    0    0        0       0\n")
GOOD = "netdev-begin\n" + NETDEV
FLAGS = ["--containall", "--cleanenv", "--no-home", "--no-mount", "bind-paths,hostfs,cwd",
         "--writable-tmpfs", "--net", "--network", "none"]
ROOT = Path(__file__).resolve().parents[2]


def remote_store(tmp_path) -> Store:
    store = Store(tmp_path / "state")
    store.put("host", "config", {"id": "hpc", "revision": "a" * 40})
    return store


def fixture_files(tmp_path):
    base = (tmp_path / "opt").resolve()
    base.mkdir()
    wrapper = base / "apptainer"
    wrapper.write_text("#!/bin/sh\n")
    wrapper.chmod(0o755)  # Linux checks X_OK; Windows does not
    image = base / "python.sif"
    image.write_bytes(IMAGE)
    return wrapper, image


@pytest.fixture
def modes(monkeypatch):
    """POSIX modes on any OS: root-owned 0755 files and dirs, unless a test overrides
    ``modes[path] = mode | "link"`` or ``modes[("uid", path)] = uid``."""
    overrides = {}
    real = os.lstat

    def fake(path):
        st = real(path)
        mode = overrides.get(str(Path(path)))
        kind = stat.S_IFLNK if mode == "link" else (stat.S_IFDIR if Path(path).is_dir() else stat.S_IFREG)
        perm = 0o755 if mode in (None, "link") else mode
        return SimpleNamespace(st_mode=kind | perm, st_uid=overrides.get(("uid", str(Path(path))), 0),
                               st_size=st.st_size)

    monkeypatch.setattr(cluster_sandbox, "_lstat", fake)
    monkeypatch.setattr(cluster_sandbox, "_uid", lambda: 1000)
    return overrides


class Terminal:
    def __init__(self, *lines):
        self.lines, self.output = list(lines), ""

    def write(self, text):
        self.output += text

    def read_line(self, prompt):
        self.output += prompt
        if not self.lines:
            raise EOFError
        return self.lines.pop(0)


def recorder(monkeypatch, probe=GOOD, code=0):
    calls = []

    def runner(argv, **kwargs):
        calls.append((argv, kwargs))
        if argv[-3:-1] == ["/bin/sh", "-c"]:
            return Result(code, probe, "")
        return Result(0, "ok", "")

    monkeypatch.setattr(cluster_sandbox, "run", runner)
    return calls


def set_(store, wrapper, image, sha=SHA, *, env=None, terminal=None, allow_user=False):
    return cluster_sandbox.set_command(store, str(wrapper), str(image), sha, env=env or {},
                                       allow_user_wrapper=allow_user, err=io.StringIO(),
                                       terminal_factory=lambda: terminal or Terminal("enable"))


def configure(store, tmp_path, monkeypatch):
    wrapper, image = fixture_files(tmp_path)
    recorder(monkeypatch)
    assert set_(store, wrapper, image) == 0
    return wrapper, image


def repo(tmp_path):
    root = tmp_path / "repo"
    if root.exists():
        return root
    root.mkdir()
    (root / "a.py").write_text("print(1)\n")
    return root


# --- default refusal -----------------------------------------------------------------

def test_cluster_refuses_run_experiment_by_default(tmp_path, monkeypatch):
    store = remote_store(tmp_path)
    monkeypatch.setattr(managed_code.shutil, "which", lambda name: "docker")
    store.put("runtime", "test_image", {"id": "sha256:" + "a" * 64, "smoke_passed": True})
    with pytest.raises(Blocked) as refused:
        managed_code.exploration_endpoint(store)
    text = str(refused.value)
    assert "run_experiment is off on this cluster Remote" in text
    assert "amazonia cluster-sandbox set" in text and "Cluster sandbox policy" in text


def test_deployment_doc_has_the_policy_section():
    text = (ROOT / "docs" / "DEPLOYMENT.md").read_text(encoding="utf-8")
    assert "\n## Cluster sandbox policy\n" in text
    section = text.split("\n## Cluster sandbox policy\n", 1)[1].split("\n## ", 1)[0]
    for needle in ("cluster-sandbox set", "cluster-sandbox show", "cluster-sandbox clear",
                   "--image-sha256", "--allow-user-wrapper", "--probe-absent", "module",
                   "sandbox-images", "probe", "P5.6"):
        assert needle in section


def test_worker_refuses_exploration_on_the_cluster(tmp_path, monkeypatch):
    store = remote_store(tmp_path)
    monkeypatch.setattr(worker, "approved_default", lambda *a: {"model": "m"})
    monkeypatch.setattr(worker, "verified_binary", lambda *a: None)
    with pytest.raises(Blocked, match="off on this cluster Remote"):
        worker.run_worker(store, project="p", task_id="t", objective="x", exploration_seconds=60)


def test_test_sandbox_env_wrapper_does_not_enable_exploration(tmp_path, monkeypatch, modes):
    store = remote_store(tmp_path)
    wrapper, _ = fixture_files(tmp_path)
    monkeypatch.setenv("AMAZONIA_TEST_SANDBOX", str(wrapper))
    with pytest.raises(Blocked, match="off on this cluster Remote"):
        managed_code.exploration_endpoint(store)


def test_env_test_sandbox_is_ignored_on_a_remote(tmp_path, monkeypatch, modes):
    store = remote_store(tmp_path)
    env_wrapper = tmp_path / "env-wrapper"
    env_wrapper.write_text("#!/bin/sh\n")
    env_wrapper.chmod(0o755)
    monkeypatch.setenv("AMAZONIA_TEST_SANDBOX", str(env_wrapper))
    monkeypatch.setenv("AMAZONIA_TEST_SANDBOX_SHA256", hashlib.sha256(env_wrapper.read_bytes()).hexdigest())
    monkeypatch.setattr(managed_code, "run", lambda *a, **k: pytest.fail("env wrapper ran"))
    assert managed_code.test_runtime_available(store) is False
    with pytest.raises(Blocked, match="off on this cluster Remote"):
        managed_code.approved_test(store, repo(tmp_path), ["pytest"], timeout=5)
    wrapper, _ = configure(store, tmp_path, monkeypatch)
    calls = recorder(monkeypatch)
    managed_code.approved_test(store, repo(tmp_path), ["pytest"], timeout=5)
    assert calls[0][0][0] == str(wrapper)
    # Off the cluster the pinned env wrapper keeps working as before.
    local = Store(tmp_path / "home")
    assert managed_code.test_runtime_available(local) is True


def test_probe_covers_install_key_dir_project_roots_and_operator_paths(tmp_path, monkeypatch, modes):
    store = remote_store(tmp_path)
    project = tmp_path / "project"
    store.put("host", "config", {"id": "hpc", "revision": "a" * 40, "roots": [str(project)]})
    wrapper, image = fixture_files(tmp_path)
    key = tmp_path / "keys" / "model-key"
    monkeypatch.setenv("AMAZONIA_MODEL_KEY_FILE", str(key))
    calls = recorder(monkeypatch)
    extra = str((tmp_path / "blue" / "data").resolve())
    assert cluster_sandbox.set_command(store, str(wrapper), str(image), SHA, env={}, err=io.StringIO(),
                                       probe_absent=[extra],
                                       terminal_factory=lambda: Terminal("enable")) == 0
    script = calls[0][0][-1]
    state = store.root.resolve()
    expected = [str(state), str(state.parent), str(key), str(key.parent), str(project), extra]
    for path in expected:
        assert f"[ -e {cluster_sandbox.shlex.quote(path)} ]" in script
    probe = store.get("host", "cluster_sandbox")["probe"]
    assert probe["absent"] == expected and probe["operator_paths"] == [extra]
    for bad in (f"present:{state.parent}\n", f"present:{key.parent}\n", f"present:{project}\n",
                f"present:{extra}\n"):
        recorder(monkeypatch, probe=bad + GOOD)
        assert cluster_sandbox.set_command(store, str(wrapper), str(image), SHA, env={}, err=io.StringIO(),
                                           probe_absent=[extra],
                                           terminal_factory=lambda: Terminal("enable")) == 1
    with pytest.raises(Blocked, match="absolute"):
        cluster_sandbox.probe(store, cluster_sandbox.validate(
            {"wrapper": str(wrapper), "image": str(image), "image_sha256": SHA}), ["relative"])


def test_home_may_be_an_empty_mount_point_only(tmp_path, monkeypatch, modes):
    store = remote_store(tmp_path)
    wrapper, image = fixture_files(tmp_path)
    calls = recorder(monkeypatch)
    assert set_(store, wrapper, image) == 0
    script = calls[0][0][-1]
    home = cluster_sandbox.shlex.quote(str(Path.home()))
    assert f"[ -e {home} ] &&" not in script  # not the strict check
    assert f"out=$(ls -A {home}) && [ -z \"$out\" ]; then :; else echo present:{home}" in script


def test_approved_tests_on_the_cluster_never_reach_docker(tmp_path, monkeypatch, modes):
    store = remote_store(tmp_path)
    store.put("runtime", "test_image", {"id": "sha256:" + "a" * 64, "smoke_passed": True})
    monkeypatch.delenv("AMAZONIA_TEST_SANDBOX", raising=False)
    monkeypatch.delenv("AMAZONIA_TEST_SANDBOX_SHA256", raising=False)
    monkeypatch.setattr(managed_code, "docker_available", lambda *a: pytest.fail("Docker probed"))
    monkeypatch.setattr(managed_code, "run", lambda *a, **k: pytest.fail("Docker run"))
    root = repo(tmp_path)
    assert managed_code.test_runtime_available(store) is False
    with pytest.raises(Blocked, match="off on this cluster Remote"):
        managed_code.approved_test(store, root, ["pytest"], timeout=5)
    wrapper, _ = configure(store, tmp_path, monkeypatch)
    calls = recorder(monkeypatch)
    assert managed_code.test_runtime_available(store) is True
    managed_code.approved_test(store, root, ["pytest"], timeout=5)
    assert calls[0][0][0] == str(wrapper) and calls[0][0][-1] == "pytest"


# --- configured wrapper ----------------------------------------------------------------

def test_configured_wrapper_runs_the_checked_copy_with_exact_isolated_argv(tmp_path, monkeypatch, modes):
    store = remote_store(tmp_path)
    wrapper, image = configure(store, tmp_path, monkeypatch)
    for name in ("AMAZONIA_EGIN_MODEL_KEY", "NAVIGATOR_API_KEY", "OPENAI_API_KEY", "GH_TOKEN"):
        monkeypatch.setenv(name, SECRET)
    monkeypatch.setenv("AMAZONIA_MODEL_KEY_FILE", "/home/u/.amazonia/model-key")
    root = repo(tmp_path)
    calls = []

    def runner(argv, **kwargs):
        calls.append((argv, kwargs))
        snapshot = Path(argv[argv.index("--bind") + 1].rsplit(":", 1)[0])
        assert (snapshot / "a.py").read_text() == "print(1)\n"
        assert Path(argv[-3]).read_bytes() == IMAGE  # the hashed copy is what runs
        return Result(0, "ok", "")

    monkeypatch.setattr(cluster_sandbox, "run", runner)
    endpoint = managed_code.exploration_endpoint(store)
    result = managed_code.offline_test(store, root, ["python", "a.py"], timeout=30, endpoint=endpoint)
    assert result.code == 0 and len(calls) == 1
    argv, kwargs = calls[0]
    snapshot = argv[argv.index("--bind") + 1].rsplit(":", 1)[0]
    copy = argv[-3]
    assert Path(copy) == store.root / "sandbox-images" / (SHA + ".sif")
    assert argv == [str(wrapper), "exec", *FLAGS, "--bind", snapshot + ":/workspace",
                    "--pwd", "/workspace", copy, "python", "a.py"]
    assert kwargs["timeout"] == 30
    env = kwargs["env"]
    assert set(env) == {"PATH", "LANG", "HOME"}
    blob = " ".join(argv) + " " + " ".join(f"{k}={v}" for k, v in env.items())
    assert SECRET not in blob and "model-key" not in blob
    assert not Path(snapshot).exists() and Path(copy).exists()  # one cached copy per sha


def test_interactive_diagnostics_use_the_same_wrapper(tmp_path, monkeypatch, modes):
    store = remote_store(tmp_path)
    wrapper, _ = configure(store, tmp_path, monkeypatch)
    seen = []
    endpoint = managed_code.exploration_endpoint(store)
    managed_code.offline_test(store, repo(tmp_path), ["python", "-V"], timeout=5, endpoint=endpoint,
                              interactive=lambda argv, **k: seen.append(argv) or Result(0, "", ""))
    assert seen[0][:2 + len(FLAGS)] == [str(wrapper), "exec", *FLAGS]


def test_probe_recorded_without_no_mount_flags_is_refused(tmp_path, monkeypatch, modes):
    store = remote_store(tmp_path)
    configure(store, tmp_path, monkeypatch)
    config = store.get("host", "cluster_sandbox")
    old = [f for f in FLAGS if f not in {"--no-mount", "bind-paths,hostfs,cwd"}]
    store.put("host", "cluster_sandbox", {**config, "probe": {**config["probe"], "isolation": old}})
    with pytest.raises(Blocked, match="isolation probe"):
        managed_code.exploration_endpoint(store)
    assert "--no-mount" in cluster_sandbox.ISOLATION and "--no-home" in cluster_sandbox.ISOLATION


def test_missing_probe_is_refused_at_use_time(tmp_path, monkeypatch, modes):
    store = remote_store(tmp_path)
    configure(store, tmp_path, monkeypatch)
    config = store.get("host", "cluster_sandbox")
    store.put("host", "cluster_sandbox", {**config, "probe": None})
    with pytest.raises(Blocked, match="isolation probe"):
        managed_code.exploration_endpoint(store)


@pytest.mark.parametrize("output,code,reason", [
    ("present:{state}\n" + GOOD, 0, "visible inside"),
    ("present:{key}\n" + GOOD, 0, "visible inside"),
    (GOOD + "  eth0: 1 2 3 4 5 6\n", 0, "eth0"),
    (GOOD, 1, "exit 1"),
    ("no netdev", 0, "unreadable"),
])
def test_set_refuses_when_the_isolation_probe_fails(tmp_path, monkeypatch, modes, output, code, reason):
    store = remote_store(tmp_path)
    wrapper, image = fixture_files(tmp_path)
    monkeypatch.setenv("AMAZONIA_MODEL_KEY_FILE", str(tmp_path / "key"))
    output = output.format(state=store.root.resolve(), key=tmp_path / "key")
    calls = recorder(monkeypatch, probe=output, code=code)
    err = io.StringIO()
    assert cluster_sandbox.set_command(store, str(wrapper), str(image), SHA, env={}, err=err,
                                       terminal_factory=lambda: Terminal("enable")) == 1
    assert reason in err.getvalue() and store.get("host", "cluster_sandbox") is None
    script = calls[0][0][-1]
    assert str(store.root.resolve()) in script and str(tmp_path / "key") in script


@pytest.mark.parametrize("target", ["wrapper", "wrapper_dir", "ancestor", "image"])
def test_group_or_world_writable_paths_are_refused(tmp_path, monkeypatch, modes, target):
    store = remote_store(tmp_path)
    wrapper, image = configure(store, tmp_path, monkeypatch)
    path = {"wrapper": wrapper, "wrapper_dir": wrapper.parent, "ancestor": wrapper.parent.parent,
            "image": image}[target]
    modes[str(path)] = 0o777
    with pytest.raises(Blocked, match="world-writable"):
        managed_code.exploration_endpoint(store)


def test_sticky_root_owned_ancestor_is_allowed_but_not_a_user_owned_one(tmp_path, monkeypatch, modes):
    store = remote_store(tmp_path)
    wrapper, _ = configure(store, tmp_path, monkeypatch)
    ancestor = str(wrapper.parent.parent)
    modes[ancestor] = 0o1777
    managed_code.exploration_endpoint(store)
    modes[("uid", ancestor)] = 1000
    with pytest.raises(Blocked, match="world-writable"):
        managed_code.exploration_endpoint(store)


def test_user_owned_wrapper_needs_the_recorded_flag(tmp_path, monkeypatch, modes):
    store = remote_store(tmp_path)
    wrapper, image = fixture_files(tmp_path)
    modes[("uid", str(wrapper))] = 1000
    recorder(monkeypatch)
    assert set_(store, wrapper, image) == 1
    assert store.get("host", "cluster_sandbox") is None
    assert set_(store, wrapper, image, allow_user=True) == 0
    assert store.get("host", "cluster_sandbox")["allow_user_wrapper"] is True
    managed_code.exploration_endpoint(store)
    modes[("uid", str(wrapper))] = 2000  # another user
    with pytest.raises(Blocked, match="not owned"):
        managed_code.exploration_endpoint(store)


def test_symlinked_wrapper_is_refused(tmp_path, monkeypatch, modes):
    store = remote_store(tmp_path)
    wrapper, _ = configure(store, tmp_path, monkeypatch)
    modes[str(wrapper)] = "link"
    with pytest.raises(Blocked, match="symlink"):
        managed_code.exploration_endpoint(store)


def test_wrapper_must_resolve_to_itself(tmp_path, monkeypatch, modes):
    store = remote_store(tmp_path)
    configure(store, tmp_path, monkeypatch)
    monkeypatch.setattr(cluster_sandbox.os.path, "realpath", lambda p: "/elsewhere/apptainer")
    with pytest.raises(Blocked, match="symlink"):
        managed_code.exploration_endpoint(store)


def test_cached_copy_is_rehashed_and_rebuilt_only_from_a_matching_source(tmp_path, monkeypatch, modes):
    store = remote_store(tmp_path)
    _, image = configure(store, tmp_path, monkeypatch)
    cached = store.root / "sandbox-images" / (SHA + ".sif")
    assert cached.read_bytes() == IMAGE
    calls = recorder(monkeypatch)
    cached.write_bytes(b"tampered")
    managed_code.approved_test(store, repo(tmp_path), ["true"], timeout=5)
    assert cached.read_bytes() == IMAGE and calls[0][0][-2] == str(cached)
    image.write_bytes(b"swapped")  # the source changing does not matter while the copy matches
    managed_code.approved_test(store, repo(tmp_path), ["true"], timeout=5)
    cached.write_bytes(b"tampered")
    monkeypatch.setattr(cluster_sandbox, "run", lambda *a, **k: pytest.fail("must not run"))
    with pytest.raises(Blocked, match="sha256"):
        managed_code.approved_test(store, repo(tmp_path), ["true"], timeout=5)
    assert not cached.exists()


def test_image_cache_is_private_and_refuses_when_space_is_short(tmp_path, monkeypatch, modes):
    store = remote_store(tmp_path)
    wrapper, image = fixture_files(tmp_path)
    monkeypatch.setattr(cluster_sandbox, "_free_bytes", lambda path: len(IMAGE) - 1)
    calls = recorder(monkeypatch)
    err = io.StringIO()
    assert cluster_sandbox.set_command(store, str(wrapper), str(image), SHA, env={}, err=err,
                                       terminal_factory=lambda: Terminal("enable")) == 1
    assert "bytes free" in err.getvalue() and not calls
    cache = store.root / "sandbox-images"
    assert not list(cache.iterdir())
    if os.name != "nt":
        assert stat.S_IMODE(os.stat(cache).st_mode) == 0o700


def test_image_sha_mismatch_is_refused_at_use_time(tmp_path, monkeypatch, modes):
    store = remote_store(tmp_path)
    _, image = configure(store, tmp_path, monkeypatch)
    endpoint = managed_code.exploration_endpoint(store)
    image.write_bytes(b"swapped")
    (store.root / "sandbox-images" / (SHA + ".sif")).unlink()
    monkeypatch.setattr(cluster_sandbox, "run", lambda *a, **k: pytest.fail("must not run"))
    with pytest.raises(Blocked, match="sha256"):
        managed_code.offline_test(store, repo(tmp_path), ["true"], timeout=5, endpoint=endpoint)


def test_bind_path_separators_are_refused(tmp_path, monkeypatch, modes):
    store = remote_store(tmp_path)
    configure(store, tmp_path, monkeypatch)
    odd = tmp_path / "a,b"
    odd.mkdir()
    monkeypatch.setattr(cluster_sandbox.tempfile, "tempdir", str(odd))
    with pytest.raises(Blocked, match="':' or ','"):
        managed_code.approved_test(store, repo(tmp_path), ["true"], timeout=5)


def test_missing_wrapper_is_refused(tmp_path, monkeypatch, modes):
    store = remote_store(tmp_path)
    wrapper, _ = configure(store, tmp_path, monkeypatch)
    wrapper.unlink()
    with pytest.raises(Blocked, match="wrapper"):
        managed_code.exploration_endpoint(store)


@pytest.mark.parametrize("wrapper,image,sha", [
    ("relative/apptainer", "/opt/x.sif", SHA),
    ("/opt/apptainer", "x.sif", SHA),
    ("/opt/apptainer", "/opt/x.sif", "nothex"),
    ("/opt/apptainer", "/opt/x.sif", None),  # the pin is mandatory
])
def test_invalid_config_is_refused(wrapper, image, sha):
    with pytest.raises(Blocked):
        cluster_sandbox.validate({"wrapper": wrapper, "image": image, "image_sha256": sha})


def test_show_neutralises_terminal_escapes(tmp_path):
    store = remote_store(tmp_path)
    store.put("host", "cluster_sandbox", {"wrapper": "/opt/\x1b[2Japptainer", "image": "/x.sif",
                                          "image_sha256": SHA})
    text = cluster_sandbox.show_text(store)
    assert "\x1b" not in text and "\\u001b" in text


# --- only the operator configures it -------------------------------------------------------

def test_set_refuses_inside_a_job_and_without_confirmation(tmp_path, monkeypatch, modes):
    store = remote_store(tmp_path)
    wrapper, image = fixture_files(tmp_path)
    recorder(monkeypatch)
    for env, terminal in (({"SLURM_JOB_ID": "1"}, Terminal("enable")),
                          ({"AMAZONIA_IN_JOB": "1"}, Terminal("enable")),
                          ({}, Terminal("yes")), ({}, Terminal())):
        assert set_(store, wrapper, image, env=env, terminal=terminal) == 1
    assert store.get("host", "cluster_sandbox") is None


def test_home_rpc_and_host_config_cannot_configure_the_wrapper(tmp_path, modes):
    from amazonia.remote import dispatch
    from amazonia import PROTOCOL
    store = remote_store(tmp_path)
    wrapper, image = fixture_files(tmp_path)
    store.put("host", "config", {"id": "hpc", "revision": "a" * 40,
                                 "cluster_sandbox": {"wrapper": str(wrapper), "image": str(image)}})
    store.put("host", "state_schema", {"version": 1, "installed_revision": "a" * 40})
    for op in ("cluster_sandbox", "configure_sandbox", "set_sandbox"):
        with pytest.raises((Blocked, KeyError, ValueError)):
            dispatch(store, {"protocol": PROTOCOL, "operation": op,
                             "payload": {"wrapper": str(wrapper), "image": str(image)}})
    assert store.get("host", "cluster_sandbox") is None
    with pytest.raises(Blocked, match="off on this cluster Remote"):
        managed_code.exploration_endpoint(store)


def test_operator_command_is_registered_on_the_login_node_parser():
    args = remote_login.build_parser().parse_args(
        ["cluster-sandbox", "set", "--wrapper", "/opt/apptainer", "--image", "/opt/x.sif",
         "--image-sha256", SHA, "--allow-user-wrapper", "--probe-absent", "/blue/a",
         "--probe-absent", "/blue/b"])
    assert args.probe_absent == ["/blue/a", "/blue/b"]
    assert args.command == "cluster-sandbox" and args.command in remote_login.COMMANDS
    assert args.allow_user_wrapper is True


# --- local unchanged ----------------------------------------------------------------------

def test_is_remote_matches_the_host_config_rule(tmp_path):
    local = Store(tmp_path / "home")
    assert not is_remote(local)
    assert is_remote(remote_store(tmp_path))


def test_local_exploration_is_unchanged(tmp_path, monkeypatch, modes):
    store = Store(tmp_path / "state")
    store.put("host", "cluster_sandbox", {"wrapper": "/opt/a", "image": "/opt/b", "image_sha256": SHA})
    assert managed_code.exploration_endpoint(store) is None  # no verified Docker image
    calls = []
    monkeypatch.setattr(managed_code, "docker_available", lambda *a: True)
    monkeypatch.setattr(managed_code.shutil, "which", lambda name: "/usr/bin/docker")
    monkeypatch.setattr(managed_code, "run", lambda argv, **k: calls.append(argv) or Result(0, "", ""))
    monkeypatch.setattr(managed_code.subprocess, "run",
                        lambda *a, **k: SimpleNamespace(returncode=0, stderr=""))
    managed_code.offline_test(store, repo(tmp_path), ["python", "-V"], timeout=5,
                              image_id="sha256:" + "b" * 64, endpoint="unix:///fixture.sock")
    assert calls[0][:3] == ["/usr/bin/docker", "--host", "unix:///fixture.sock"]
    assert "--network=none" in calls[0]


# --- real POSIX modes ---------------------------------------------------------------------

@pytest.mark.skipif(os.name == "nt", reason="real POSIX modes and symlinks")
def test_real_posix_modes(tmp_path):
    wrapper, image = fixture_files(tmp_path)
    wrapper.chmod(0o755)
    image.chmod(0o644)
    for parent in [wrapper.parent, *wrapper.parent.parents]:
        mode = os.lstat(parent).st_mode
        if mode & 0o022 and not (mode & stat.S_ISVTX and os.lstat(parent).st_uid == 0):
            pytest.skip(f"{parent} is group/world-writable on this runner")
    config = {"wrapper": str(wrapper), "image": str(image), "image_sha256": SHA,
              "allow_user_wrapper": True}
    cluster_sandbox.verify(config, probed=False)
    if os.getuid() != 0:
        with pytest.raises(Blocked, match="not owned by root"):
            cluster_sandbox.verify({**config, "allow_user_wrapper": False}, probed=False)
    wrapper.chmod(0o757)
    with pytest.raises(Blocked, match="world-writable"):
        cluster_sandbox.verify(config, probed=False)
    wrapper.chmod(0o755)
    wrapper.parent.chmod(0o777)
    try:
        with pytest.raises(Blocked, match="world-writable"):
            cluster_sandbox.verify(config, probed=False)
    finally:
        wrapper.parent.chmod(0o755)
    link = wrapper.parent / "linked"
    link.symlink_to(wrapper)
    with pytest.raises(Blocked, match="symlink"):
        cluster_sandbox.verify({**config, "wrapper": str(link)}, probed=False)
