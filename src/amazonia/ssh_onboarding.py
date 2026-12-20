"""One key-only SSH onboarding command for Home and a scheduled Remote branch.

The operator provides hostname, username and an existing private-key *path*.
The SSH server key must already match a verified known_hosts entry. The
scientific Remote needs an explicitly approved SLURM partition, project root
and site resource ceilings; these are never guessed from hostname or hardware.
No Duo/password flow, login-node installation, hidden sudo, or raw SSH agent
shell is added by this command.
"""
from __future__ import annotations

import getpass
import re
import sys
from dataclasses import asdict, replace
from pathlib import Path, PurePosixPath

from .bootstrap_package import source_checkout
from .home import Home
from .installation import vault_path
from .process import checked
from .remote_transport import Host, absolute_posix
from .ssh_setup_checks import (_answer, _positive, _confirm, _read_remote, _slurm_partitions,
                               _execution_backend, _bootstrap_python, _tmux_contract, _installation_contract)
from .ssh_sessions import SSHProfile
from .storage import Blocked, Store, digest, ident


def _local_checkout() -> tuple[Path, str]:
    """Never build the Remote from uncommitted or a foreign Git source."""
    root = Path.cwd().resolve()
    candidate = source_checkout(str(root))
    checkout = Path(candidate)
    revision = checked(["git", "-C", str(checkout), "rev-parse", "HEAD"],
                       timeout=20).strip()
    if not re.fullmatch(r"[a-f0-9]{40}", revision):
        raise Blocked("Cannot identify a pinned AMAZONIA Git commit")
    return checkout, revision


def _save_profile(store: Store, profile: SSHProfile) -> None:
    current = store.get("ssh_profiles", profile.alias)
    record = asdict(profile)
    if current and asdict(SSHProfile(**current)) != record:
        if any(row.get("host", {}).get("ssh_alias") == profile.alias
               for row in store.items("hosts")):
            raise Blocked("SSH alias belongs to a registered Remote; migrate explicitly")
        if not _confirm("Replace the existing connection settings for " + profile.alias + "?"):
            raise Blocked("Connection profile unchanged")
    if not current or asdict(SSHProfile(**current)) != record:
        store.put("ssh_profiles", profile.alias, record)


def _record_connection(home: Home, profile: SSHProfile, *, status: str,
                       remote_root: str = "", revision: str = "",
                       job_id: str = "") -> None:
    """Keep metadata in local technical memory and a private Obsidian note.

    Never persist the private key bytes, local key path, passphrase,
    credentials or raw host terminal output in the vault.
    """
    text = "\n".join([
        "SSH connection: " + profile.alias,
        "Hostname: " + profile.hostname,
        "Remote username: " + profile.username,
        "SSH port: " + str(profile.port),
        "Authentication: existing operator-owned SSH key (no key material saved).",
        "SLURM executable directory: " + (profile.slurm_bin or "not separately configured"),
        "Host-key trust: verified via the user's known_hosts during connection.",
        "Remote branch status: " + status,
        "Remote installation directory: " + (remote_root or "not configured"),
        "Pinned AMAZONIA Git revision: " + (revision or "not configured"),
        "Bootstrap execution: " + (job_id or "not submitted"),
        "Status is an observation, not proof of installation or scientific validation.",
    ])
    # An append-only note is identified by its exact, non-secret content.
    # An earlier connection may gain a verified SLURM path or install job;
    # using only its host/status as an ID would reuse a receipt for new text.
    update = {
        "id": "ssh-" + digest(["ssh-observation-v2", profile.alias, text])[:40],
        "project": "infrastructure",
        "source": "operator_verified_ssh",
        "text": text,
    }
    try:
        home.vault.import_update(update)
    except (Blocked, OSError, ValueError):
        # Vault notes are secondary observations, not the authority for SSH
        # authentication or installation. Preserve the conflicting note and
        # continue setup; never overwrite or delete user-edited research data.
        print("WARNING  Infrastructure note could not be saved. "
              "SSH setup continues; review the local Obsidian vault separately.")


def _profile_from_terminal(store: Store) -> SSHProfile:
    hostname = _answer("SSH hostname (cluster login host)")
    suggested_alias = re.sub(r"[^a-zA-Z0-9_.-]", "-", hostname)[:70]
    previous = store.get("ssh_profiles", suggested_alias)
    previous = SSHProfile(**previous) if previous and previous.get("hostname") == hostname else None
    username = _answer("SSH username", previous.username if previous else getpass.getuser())
    # Reusing an existing verified connection should not require retyping its
    # key path; never guess a different private key for a new hostname/user.
    default_key = (previous.key if previous and previous.username == username
                   and Path(previous.key).is_file()
                   else str(Path.home() / ".ssh" / "id_ed25519"))
    key = Path(_answer("Existing private key file", default_key).strip('"')).expanduser()
    if not key.is_absolute() or key.is_symlink() or not key.is_file() or key.name.endswith(".pub"):
        raise Blocked("Select an existing absolute private-key file path (not a .pub file)")
    port = _positive("SSH port", previous.port if previous else 22, 65535)
    alias = ident(_answer("Connection name", suggested_alias))
    # Key authentication only. Duo/keyboard-interactive is intentionally not
    # available in the new public onboarding command.
    return SSHProfile(alias, hostname, username, str(key.resolve()), "key", port)


def check_remote(state: Path, alias: str) -> int:
    from .verification import describe_ssh_verification, verify_ssh

    home = Home(state, vault_path(state))
    try:
        receipt = verify_ssh(home, None, alias)
        for line in describe_ssh_verification(receipt):
            print(line)
        return 0 if receipt["status"] == "verified" else 1
    finally:
        home.ssh_sessions.close()


def setup_remote(state: Path, *, python: str | None = None) -> int:
    """Connect, register Home SSH metadata, and submit a reviewed Remote install."""
    if not sys.stdin.isatty():
        raise Blocked("Run amazonia ssh from your own interactive terminal")
    if python is not None:
        python = absolute_posix(python)
    home = Home(Path(state), vault_path(state))
    try:
        print("\nAMAZONIA — SSH connection (SSH-key authentication only)")
        profile = _profile_from_terminal(home.store)
        saved = home.store.get("ssh_profiles", profile.alias)
        if saved:
            previous = SSHProfile(**saved)
            # Preserve the previously verified SLURM path across retries
            # when the actual SSH identity has not changed.
            if all(getattr(previous, field) == getattr(profile, field)
                   for field in ("alias", "hostname", "username", "key", "auth", "port")):
                profile = replace(profile, slurm_bin=previous.slurm_bin)
        _save_profile(home.store, profile)
        print("Verifying the SSH host key against your existing known_hosts.")
        home.ssh_sessions.connect(profile.alias)
        print("PASS  SSH identity and user verified: " + profile.alias)
        # The SSH profile is durable, but research memory is added only after
        # a real, verified connection, not on an attempted login.
        _record_connection(home, profile, status="ssh_verified")

        remote_home = _read_remote(home, profile.alias, ["pwd"],
                                   label="Remote login directory")
        remote_home = absolute_posix(remote_home)
        print("\nAMAZONIA Remote (sucursal) installation")
        print("Choose where AMAZONIA itself will be installed on this HPC.")
        print("This is NOT your research-data directory. The location may be new.")
        remote_root = absolute_posix(_answer(
            "AMAZONIA Remote installation directory (absolute HPC path)",
            str(PurePosixPath(remote_home) / ".amazonia-remote")))
        try:
            backend = _execution_backend(home, profile.alias)
            registered = home.store.get("hosts", profile.alias, {}).get("host", {})
            pinned_python = registered.get("bootstrap_python", "python3") if registered else None
            bootstrap_python = _bootstrap_python(home, profile.alias, python or pinned_python)
            details = _installation_contract(home, profile.alias, remote_root, backend, bootstrap_python)
        except Blocked as exc:
            print("SSH connected. Remote installation not submitted: " + str(exc))
            print("Remote setup requires an approved backend, project root and resource ceilings.")
            return 1
        checkout, revision = _local_checkout()
        host = Host(profile.alias, profile.alias, details["remote_root"], revision,
                    bootstrap_python=bootstrap_python, execution_backend=backend)
        print("\nRemote installation review:")
        print("  Verified SSH host: " + profile.hostname)
        print("  AMAZONIA Remote installation path: " + host.root)
        print("  Existing research project directory: " + details["project_root"])
        print("  Git revision: " + revision)
        print("  Execution backend: " + backend)
        print("  Bootstrap Python: " + bootstrap_python)
        print("  Bootstrap CPU allocation: " + str(asdict(details["resources"])))
        print("  Approved site ceilings: " + str(details["policy"]))
        print("  Installation runs on a scheduled compute node." if backend == "slurm"
              else "  Installation runs in an approved detached tmux session on this server.")
        if not _confirm("Install AMAZONIA Remote at this path using " + backend):
            print("No installation submitted; the verified SSH connection was saved.")
            return 0
        rec = home.register_host(host, roots=[details["project_root"]],
                                 resources=details["resources"], policy=details["policy"])
        status = rec.get("status", "unknown")
        job = str(rec.get("bootstrap_job_id", ""))
        profile = home.ssh_sessions.profile(profile.alias)
        _record_connection(home, profile, status=status, remote_root=host.root,
                           revision=revision, job_id=job)
        print("Remote installation: " + status + (", " + backend + " job " + job if job else ""))
        print("AMAZONIA saved the SSH connection and Remote installation status locally.")
        if status == "bootstrap_submitted":
            print("AMAZONIA Remote installation submitted to " + backend + "; installation is "
                  "not yet verified complete. Cluster work can continue only "
                  "after Remote readiness is confirmed.")
        print(f"Check installation with 'amazonia ssh --check {profile.alias}'. "
              f"In each new chat process, type '/ssh-connect {profile.alias}' to connect and check readiness.")
        return 0
    finally:
        home.ssh_sessions.close()
