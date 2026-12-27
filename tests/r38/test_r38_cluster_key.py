"""P5.1: the model key reaches compute nodes only through a 0600 key file read at step time.

Offline: SLURM is a fake runner, the Remote transport is the existing fake SSH runner,
and Egin is the placeholder binary with a scripted runner.
"""
import json
import shutil
import subprocess
import os
import stat
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from amazonia import cluster_key
from amazonia.egin_runtime import EginSession, model_settings
from amazonia.egin_step import step_environment
from amazonia.models import Resources
from amazonia.process import Result
from amazonia.providers import byok_selection, credential_name, credential_source, read_credential
from amazonia.route_context import NAVIGATOR_NEMOTRON
from amazonia.slurm import Slurm, write_script
from amazonia.storage import Blocked, Store, checksum

SECRET = "sk-test-only-navigator-0123456789"
ENV_NAME = credential_name(NAVIGATOR_NEMOTRON)


def fake_stat(monkeypatch, *, mode=0o600, uid=1000, link=False, regular=True):
    """Present the real file with chosen mode/owner, so the checks run on Windows too."""
    real_l, real_f = os.lstat, os.fstat
    kind = stat.S_IFLNK if link else stat.S_IFREG if regular else stat.S_IFDIR

    def shaped(st, k):
        return SimpleNamespace(st_mode=k | mode, st_uid=uid, st_dev=st.st_dev, st_ino=st.st_ino)

    monkeypatch.setattr(cluster_key, "_lstat", lambda p: shaped(real_l(p), kind))
    monkeypatch.setattr(cluster_key, "_fstat", lambda fd: shaped(real_f(fd), stat.S_IFREG))
    monkeypatch.setattr(cluster_key, "_uid", lambda: 1000)


@pytest.fixture
def allocation(tmp_path, monkeypatch):
    """A compute allocation whose login shell leaked the key into the environment."""
    path = tmp_path / "model-key"
    path.write_text(SECRET + "\n")
    monkeypatch.setenv("SLURM_JOB_ID", "4242")
    monkeypatch.setenv(cluster_key.JOB_VARIABLE, "1")
    monkeypatch.setenv(cluster_key.PATH_VARIABLE, str(path))
    monkeypatch.setenv(ENV_NAME, "sk-leaked-environment-key")
    return path


def submit(tmp_path, **kwargs):
    calls = []

    def runner(argv, **kw):
        calls.append((argv, kw))
        return Result(0, "1234;cluster\n", "")
    resources = Resources("cpu", 2, 1000, 30)
    profile = {"observed_at": time.time(), "nodes": [{
        "partition": "cpu", "cpus": 16, "memory_mb": 128000, "minutes": 120, "gpus": 0}]}
    policy = {"partitions": {"cpu": {"cpus": 16, "memory_mb": 128000, "minutes": 120,
                                     "gpus": 0, "accounts": [""], "qos": [""]}}}
    Slurm(runner=runner).submit(name="az-test", resources=resources, cwd=tmp_path,
                                script=tmp_path / "job.sh", log=tmp_path / "job.log",
                                profile=profile, policy=policy, **kwargs)
    return calls


def test_sbatch_uses_export_none_and_never_carries_the_key(tmp_path, monkeypatch):
    monkeypatch.setenv(ENV_NAME, SECRET)
    monkeypatch.setenv(cluster_key.PATH_VARIABLE, "/blue/group/user/.amazonia-key")
    script = tmp_path / "job.sh"
    write_script(script, ["/opt/py/bin/python", "-m", "amazonia.cli", "_controller"],
                 exports={"AMAZONIA_INPUTS": "/blue/x/inputs.json"})
    calls = submit(tmp_path)
    argv, kwargs = calls[-1]
    assert "--export=NONE" in argv
    assert not any(a.startswith("--export=") and a != "--export=NONE" for a in argv)
    text = script.read_text()
    for blob in (" ".join(argv), json.dumps(kwargs, default=str), text):
        assert SECRET not in blob
    assert ENV_NAME not in text
    assert "export AMAZONIA_MODEL_KEY_FILE=/blue/group/user/.amazonia-key" in text
    assert "export AMAZONIA_INPUTS=" in text
    with pytest.raises(ValueError, match="credential"):
        write_script(script, ["echo"], exports={ENV_NAME: SECRET})


def test_bootstrap_submission_uses_export_none():
    from amazonia.bootstrap_package import PACKAGING_SHA256, PACKAGING_WHEEL
    from amazonia.remote import Host, Remote
    calls = []

    def runner(argv, **kwargs):
        calls.append((argv, kwargs))
        return Result(0, "12345;cluster", "")
    remote = Remote(Host("cluster", "sshconfig", "/remote/amazonia", "a" * 40), runner=runner)
    policy = {"partitions": {"cpu": {"cpus": 2, "memory_mb": 4000, "minutes": 30,
                                     "accounts": ["account"], "qos": ["normal"]}}}
    bundle = {"revision": "a" * 40, "name": "amazonia_research-0.1.0a1-py3-none-any.whl",
              "sha256": "b" * 64, "size_bytes": 1000}
    dependency = {"revision": "a" * 40, "name": PACKAGING_WHEEL,
                  "sha256": PACKAGING_SHA256, "size_bytes": 140_000}
    remote.bootstrap(resources=Resources("cpu", 1, 1000, 10, account="account", qos="normal"),
                     roots=["/science/blueberry"], policy=policy, bundle=bundle,
                     dependency=dependency)
    assert "--export=NONE" in " ".join(calls[0][0])


@pytest.mark.parametrize("shape, match", [
    ({"mode": 0o640}, "group or other permission"),
    ({"mode": 0o604}, "group or other permission"),
    ({"uid": 2000}, "not by you"),
    ({"link": True}, "symlink"),
    ({"regular": False}, "not a regular file"),
])
def test_unsafe_key_file_is_refused_with_next_step(allocation, monkeypatch, shape, match):
    fake_stat(monkeypatch, **shape)
    with pytest.raises(Blocked, match=match) as caught:
        model_settings(NAVIGATOR_NEMOTRON)
    assert SECRET not in str(caught.value)
    assert str(allocation) in str(caught.value)


def test_missing_key_file_names_the_setup_command(allocation):
    allocation.unlink()
    with pytest.raises(Blocked, match="umask 077; cat >") as caught:
        model_settings(NAVIGATOR_NEMOTRON)
    assert ENV_NAME + " is set in the environment but is ignored" in str(caught.value)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes, owners and symlinks")
def test_real_posix_file_checks(allocation, tmp_path):
    allocation.chmod(0o644)
    with pytest.raises(Blocked, match="group or other permission"):
        cluster_key.read_key_file()
    allocation.chmod(0o600)
    assert cluster_key.read_key_file() == SECRET
    link = tmp_path / "link"
    link.symlink_to(allocation)
    with pytest.raises(Blocked, match="symlink"):
        cluster_key.read_key_file(link)


def test_child_env_gets_the_file_key_not_the_environment(allocation, monkeypatch):
    fake_stat(monkeypatch)
    settings, credentials = model_settings(NAVIGATOR_NEMOTRON)
    assert credentials == {"AMAZONIA_EGIN_MODEL_KEY": SECRET}
    assert SECRET not in json.dumps(settings)
    env = step_environment(credentials, "http://127.0.0.1:1/rpc", "token")
    assert env["AMAZONIA_EGIN_MODEL_KEY"] == SECRET
    assert ENV_NAME not in env and cluster_key.PATH_VARIABLE not in env


def test_key_is_read_each_step_and_absent_from_argv_logs_and_traces(
        allocation, monkeypatch, tmp_path):
    fake_stat(monkeypatch)
    binary = tmp_path / "egin"
    binary.write_text("test-only binary placeholder")
    monkeypatch.setenv("AMAZONIA_EGIN_BIN", str(binary))
    monkeypatch.setenv("AMAZONIA_EGIN_SHA256", checksum(binary))
    seen = []

    def ping() -> str:
        """Fixture capability."""
        return "pong"

    def runner(argv, **kwargs):
        seen.append((list(argv), kwargs["env"]["AMAZONIA_EGIN_MODEL_KEY"]))
        assert SECRET not in json.dumps(argv) + kwargs["data"]
        if len(seen) % 2 == 1:
            result = {"messages": [{"role": "user", "content": "hello"}],
                      "events": [{"type": "tool_result", "output": "pong"}],
                      "stats": {"model_calls": 1}, "status": "running"}
        else:
            result = {"messages": json.loads(kwargs["data"])["messages"]
                      + [{"role": "assistant", "content": "ready"}],
                      "events": [{"type": "done", "text": "ready"}],
                      "stats": {"model_calls": 2}, "status": "done"}
        return Result(0, json.dumps({"result": result}) + "\n", "")

    store = Store(tmp_path / "state")
    session = EginSession(store, "core", NAVIGATOR_NEMOTRON, "Be helpful", [ping], runner=runner)
    assert session.turn("hello", max_steps=3)["text"] == "ready"
    allocation.write_text("sk-rotated-key\n")  # read at step time, not at submission
    other = EginSession(store, "core2", NAVIGATOR_NEMOTRON, "Be helpful", [ping], runner=runner)
    assert other.turn("hello", max_steps=3)["text"] == "ready"
    assert [key for _, key in seen] == [SECRET, SECRET, "sk-rotated-key", "sk-rotated-key"]
    for path in (tmp_path / "state").rglob("*"):
        if path.is_file():
            data = path.read_bytes()
            assert SECRET.encode() not in data and b"sk-rotated-key" not in data, path


def test_outside_an_allocation_the_existing_sources_still_apply(monkeypatch):
    monkeypatch.delenv("SLURM_JOB_ID", raising=False)
    monkeypatch.setenv(ENV_NAME, SECRET)
    assert model_settings(NAVIGATOR_NEMOTRON)[1] == {"AMAZONIA_EGIN_MODEL_KEY": SECRET}


OTHER = byok_selection("chat-completions", "https://gateway.example.org/v1", "other-model")


def test_byok_scope_never_gets_the_navigator_key(allocation, monkeypatch):
    fake_stat(monkeypatch)
    other = credential_name(OTHER)
    assert other != ENV_NAME
    with pytest.raises(Blocked, match="model-key." + other):
        model_settings(OTHER)
    (allocation.parent / ("model-key." + other)).write_text("sk-other-gateway\n")
    assert model_settings(OTHER)[1] == {"AMAZONIA_EGIN_MODEL_KEY": "sk-other-gateway"}
    (allocation.parent / "model-key.OLLAMA_API_KEY").write_text("ollama-key\n")
    assert model_settings("ollama-cloud:gemma4:31b")[1] == {
        "AMAZONIA_EGIN_MODEL_KEY": "ollama-key"}
    assert model_settings(NAVIGATOR_NEMOTRON)[1] == {"AMAZONIA_EGIN_MODEL_KEY": SECRET}


def test_setup_and_probe_callers_see_a_missing_key_as_no_key(allocation, monkeypatch):
    allocation.unlink()
    assert read_credential(NAVIGATOR_NEMOTRON) is None
    assert credential_source(NAVIGATOR_NEMOTRON) == "key file " + str(allocation)


def test_slurm_job_id_alone_is_not_the_batch_step_path(allocation, monkeypatch):
    monkeypatch.delenv(cluster_key.JOB_VARIABLE)
    assert read_credential(NAVIGATOR_NEMOTRON, step=True) == "sk-leaked-environment-key"
    assert credential_source(NAVIGATOR_NEMOTRON) == "environment variable"


def test_ownership_error_names_both_uids_and_the_directory_fix(allocation, monkeypatch):
    fake_stat(monkeypatch, uid=2000)
    with pytest.raises(Blocked) as caught:
        cluster_key.read_key_file(allocation)
    text = str(caught.value)
    assert "uid 2000" in text and "uid 1000" in text and "chmod 700" in text


def test_oversized_key_file_is_refused(allocation, monkeypatch):
    fake_stat(monkeypatch)
    allocation.write_text("k" * 5000)
    with pytest.raises(Blocked, match="too large"):
        cluster_key.read_key_file(allocation)


def test_tilde_is_expanded_the_same_way_for_reader_and_script(tmp_path, monkeypatch):
    monkeypatch.setenv(cluster_key.PATH_VARIABLE, "~/keys/model-key")
    exported = cluster_key.script_exports()[cluster_key.PATH_VARIABLE]
    assert "~" not in exported
    assert str(cluster_key.key_file_path()) == str(Path(exported))
    monkeypatch.setenv(cluster_key.PATH_VARIABLE, "relative/key")
    with pytest.raises(Blocked, match="absolute"):
        cluster_key.script_exports()


def test_scripts_restore_step_inheritance_and_forward_network_settings(tmp_path, monkeypatch):
    for name in cluster_key.NETWORK_VARIABLES + (cluster_key.PATH_VARIABLE,):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("https_proxy", "http://proxy.ufl.edu:3128")
    monkeypatch.setenv("NO_PROXY", "localhost,127.0.0.1")
    monkeypatch.setenv("SSL_CERT_FILE", "/etc/pki/tls/cert.pem")
    script = tmp_path / "job.sh"
    write_script(script, ["/bin/true"], exports={"AMAZONIA_INPUTS": "/x"})
    lines = script.read_text().splitlines()
    assert "export AMAZONIA_IN_JOB=1" in lines
    assert "export https_proxy=http://proxy.ufl.edu:3128" in lines
    assert "export NO_PROXY=localhost,127.0.0.1" in lines
    assert "export SSL_CERT_FILE=/etc/pki/tls/cert.pem" in lines
    assert any(line.startswith('if [ -n "${TMPDIR:-}" ]') for line in lines)
    last_export = max(i for i, line in enumerate(lines)
                      if line.startswith("export ") and "SLURM_EXPORT_ENV" not in line)
    assert lines.index("export SLURM_EXPORT_ENV=ALL") == last_export + 1
    monkeypatch.setenv("HTTPS_PROXY", "http://user:pw@proxy.ufl.edu:3128")
    with pytest.raises(Blocked, match="credentials"):
        write_script(script, ["/bin/true"])


def test_bootstrap_script_sets_home_and_restores_step_inheritance():
    from amazonia.bootstrap_package import PACKAGING_SHA256, PACKAGING_WHEEL
    from amazonia.remote import Host, Remote
    calls = []
    remote = Remote(Host("cluster", "sshconfig", "/remote/amazonia", "a" * 40),
                    runner=lambda argv, **kw: calls.append(kw) or Result(0, "1;c", ""))
    policy = {"partitions": {"cpu": {"cpus": 2, "memory_mb": 4000, "minutes": 30,
                                     "accounts": ["a"], "qos": ["n"]}}}
    wheel = {"revision": "a" * 40, "name": "amazonia_research-0.1.0a1-py3-none-any.whl",
             "sha256": "b" * 64, "size_bytes": 1000}
    remote.bootstrap(resources=Resources("cpu", 1, 1000, 10, account="a", qos="n"),
                     roots=["/science/x"], policy=policy, bundle=wheel,
                     dependency={**wheel, "name": PACKAGING_WHEEL, "sha256": PACKAGING_SHA256})
    script = calls[0]["data"]
    assert 'export HOME="${HOME:-$(cd ~ && pwd)}"' in script
    assert "export SLURM_EXPORT_ENV=ALL" in script
    assert "AMAZONIA_IN_JOB" not in script


def test_egin_child_gets_proxy_and_ca_but_not_proxy_userinfo(monkeypatch):
    monkeypatch.setenv("https_proxy", "http://proxy.ufl.edu:3128")
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", "/etc/ca.pem")
    monkeypatch.setenv("HTTP_PROXY", "http://user:pw@proxy:3128")
    env = step_environment({"AMAZONIA_EGIN_MODEL_KEY": "k"}, "http://127.0.0.1:1/rpc", "t")
    env = {k.upper(): v for k, v in env.items()}  # Windows environ keys are upper case
    assert env["HTTPS_PROXY"] == "http://proxy.ufl.edu:3128"
    assert env["REQUESTS_CA_BUNDLE"] == "/etc/ca.pem"
    assert "HTTP_PROXY" not in env


@pytest.mark.skipif(sys.platform == "win32" or not shutil.which("bash"),
                    reason="runs the generated script under env -i bash")
def test_generated_script_runs_with_an_empty_environment(tmp_path, monkeypatch):
    monkeypatch.setenv(cluster_key.PATH_VARIABLE, str(tmp_path / "model-key"))
    monkeypatch.setenv(ENV_NAME, SECRET)
    script = tmp_path / "job.sh"
    write_script(script, ["/usr/bin/env"])
    out = subprocess.run(["env", "-i", "SLURM_JOB_ID=7", "bash", str(script)],
                         capture_output=True, text=True, timeout=30, check=True).stdout
    seen = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
    assert seen["AMAZONIA_IN_JOB"] == "1" and seen["SLURM_EXPORT_ENV"] == "ALL"
    assert seen["HOME"].startswith("/") and "/usr/bin" in seen["PATH"]
    assert seen[cluster_key.PATH_VARIABLE] == str(tmp_path / "model-key")
    assert SECRET not in out and ENV_NAME not in out
