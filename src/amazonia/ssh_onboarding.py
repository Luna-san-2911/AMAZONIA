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
import json
import re
import sys
from dataclasses import asdict, replace
from pathlib import Path, PurePosixPath

from .bootstrap_package import source_checkout
from .home import Home
from .installation import vault_path
from .models import Resources
from .process import checked
from .remote import Host, absolute_posix
from .ssh_sessions import SSHProfile
from .storage import Blocked, Store, digest, ident


def _answer(message: str, default: str = "") -> str:
    value = input(message + (f" [{default}]" if default else "") + ": ").strip()
    return value or default


def _positive(label: str, default: int, max_value: int) -> int:
    raw = _answer(label, str(default))
    try:
        value = int(raw)
    except ValueError:
        raise Blocked(label + " must be an integer") from None
    if not 1 <= value <= max_value:
        raise Blocked(label + f" must be between 1 and {max_value}")
    return value


def _confirm(question: str) -> bool:
    return input(question + " [y/N]: ").strip().lower() in {"y", "yes"}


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


def _read_remote(home: Home, alias: str, argv: list[str], *, label: str) -> str:
    reply = home.ssh_sessions.request(alias, argv, timeout=30)
    if reply.code:
        error = (reply.stderr or reply.stdout).strip()[-500:]
        raise Blocked(label + " failed (exit " + str(reply.code) + "): " +
                      (error or "No diagnostic text returned"))
    return reply.stdout.strip()


def _slurm_partitions(home: Home, alias: str) -> list[str]:
    """Discover SLURM without assuming login-shell modules are inherited.

    Ordinary clusters need no extra configuration. If the noninteractive
    command fails, accept an operator-verified *directory*, confirm essential
    executables there, persist it, then rerun the exact inventory query.
    """
    argv = ["sinfo", "-h", "-o", "%P"]
    reply = home.ssh_sessions.request(alias, argv, timeout=30)
    if reply.code:
        diagnostic = (reply.stderr or reply.stdout).strip()[-500:]
        print("SLURM was not available in this non-interactive SSH session "
              "(exit " + str(reply.code) + ").")
        if diagnostic:
            print("Remote diagnostic: " + diagnostic)
        print("Some clusters load SLURM with a login module that is absent "
              "in non-interactive SSH.")
        directory = _answer(
            "Remote SLURM bin directory (absolute path; Enter to stop)")
        if not directory:
            raise Blocked("SLURM discovery stopped. No Remote installation submitted.")
        # The SSHProfile validates this path as a single POSIX directory.
        candidate = replace(home.ssh_sessions.profile(alias), slurm_bin=directory)
        # Verify command availability on the authenticated remote host using
        # literal argv. Do not load user startup files, run arbitrary shell
        # snippets, or install software on the login node.
        for program in ("sinfo", "sbatch", "squeue", "sacct"):
            executable = str(PurePosixPath(candidate.slurm_bin) / program)
            check = home.ssh_sessions.request(
                alias, ["test", "-x", executable], timeout=20)
            if check.code:
                raise Blocked("SLURM directory is missing executable " + executable +
                              "; no path settings were changed")
        home.ssh_sessions.set_slurm_bin(alias, candidate.slurm_bin)
        reply = home.ssh_sessions.request(alias, argv, timeout=30)
        if not reply.code:
            print("PASS  SLURM available without an interactive login shell.")
    if reply.code:
        error = (reply.stderr or reply.stdout).strip()[-500:]
        raise Blocked("SLURM partition inventory failed (exit " + str(reply.code)
                      + "): " + (error or "No remote diagnostic available"))
    return sorted(set(p.rstrip("*") for p in reply.stdout.splitlines()
                      if p.strip()))


def _execution_backend(home: Home, alias: str) -> str:
    """Detect deterministically, never bypass an available site scheduler."""
    slurm = home.ssh_sessions.request(alias, ["sinfo", "-h", "-o", "%P"], timeout=30)
    if not slurm.code:
        return "slurm"
    tmux = home.ssh_sessions.request(alias, ["tmux", "-V"], timeout=20)
    if tmux.code:
        return "slurm"  # Preserve the established SLURM module-path recovery.
    print("SLURM unavailable; tmux available on this Linux server.")
    answer = _answer("Execution backend (tmux or slurm)", "tmux").lower()
    if answer not in {"tmux", "slurm"}:
        raise Blocked("Choose tmux or slurm explicitly")
    return answer


def _tmux_contract(home: Home, alias: str, remote_root: str) -> dict:
    """Operator approves direct host ceilings; tmux is not a resource scheduler."""
    code = (
        "import json,os,subprocess,shutil;"
        "cpus=len(os.sched_getaffinity(0));"
        "mem=int(next(x.split()[1] for x in open('/proc/meminfo') "
        "if x.startswith('MemTotal:')))//1024;"
        "gpu=[];"
        "r=subprocess.run(['nvidia-smi','--query-gpu=uuid',"
        "'--format=csv,noheader,nounits'],text=True,capture_output=True,timeout=10) "
        "if shutil.which('nvidia-smi') else None;"
        "gpu=[x.strip() for x in r.stdout.splitlines()] if r is not None "
        "and r.returncode==0 else [];"
        "print(json.dumps(dict(cpus=cpus,memory_mb=mem,gpu_devices=gpu)))"
    )
    reply = home.ssh_sessions.request(alias, ["python3", "-c", code], timeout=30)
    if reply.code:
        raise Blocked("Direct host requires accessible Python 3 and resource inventory")
    try:
        inventory = json.loads(reply.stdout)
        ncpu, nmem = int(inventory["cpus"]), int(inventory["memory_mb"])
        devices = inventory["gpu_devices"]
        if (ncpu < 1 or nmem < 2048 or not isinstance(devices, list)
                or any(not re.fullmatch(r"GPU-[A-Za-z0-9-]+", x)
                       for x in devices)):
            raise ValueError("Unusable resource inventory")
    except (KeyError, TypeError, ValueError) as exc:
        raise Blocked("Invalid direct host resource inventory") from exc
    project_root = absolute_posix(_answer(
        "Existing research project directory (separate from AMAZONIA installation)"))
    if (project_root == remote_root
            or PurePosixPath(project_root) in PurePosixPath(remote_root).parents
            or PurePosixPath(remote_root) in PurePosixPath(project_root).parents):
        raise Blocked("Remote installation and scientific project directories must be separate")
    _read_remote(home, alias, ["test", "-d", project_root], label="Project directory")
    print("Direct execution is allowed only on a server where the owner permits it.")
    print("Detected capacity: " + str(ncpu) + " CPUs, "
          + str(nmem) + " MB RAM, " + str(len(devices)) + " GPUs.")
    cpus = _positive("Maximum CPUs for AMAZONIA", min(ncpu, 4), ncpu)
    memory = _positive("Maximum memory for AMAZONIA (MB)", min(nmem, 8192), nmem)
    gpu_raw = _answer("Maximum GPUs for AMAZONIA", "0")
    try:
        gpu_count = int(gpu_raw)
    except ValueError:
        raise Blocked("GPU limit must be an integer") from None
    if not 0 <= gpu_count <= len(devices):
        raise Blocked("GPU limit exceeds observed devices")
    parallel = _positive("Maximum concurrent scientific steps", 5, 5)
    print("tmux execution has no mandatory walltime. CPU/GPU-minute budgets "
          "remain bounded planning and reasoning allowances.")
    resources = Resources("direct", 1, min(memory, 2048), 30)
    policy = {
        "execution_backend": "tmux",
        "direct_execution_authorized": True,
        "unlimited_walltime": True,
        "max_active_steps": parallel,
        "gpu_devices": devices[:gpu_count],
        "partitions": {"direct": {"cpus": cpus, "memory_mb": memory,
                                  "gpus": gpu_count, "minutes": 100000,
                                  "accounts": [""], "qos": [""]}}
    }
    return {"project_root": project_root, "remote_root": remote_root,
            "resources": resources, "policy": policy}


def _installation_contract(home: Home, alias: str, remote_root: str,
                           backend: str = "slurm") -> dict:
    if backend == "tmux":
        return _tmux_contract(home, alias, remote_root)
    if backend != "slurm":
        raise Blocked("Unsupported execution backend")
    partitions = _slurm_partitions(home, alias)
    if not partitions:
        raise Blocked("No SLURM partitions were reported; cannot install a compute-node Remote")
    print("Available SLURM partitions: " + ", ".join(partitions[:25]))
    partition = ident(_answer("Partition for Remote installation", partitions[0]))
    if partition not in partitions:
        raise Blocked("Choose a partition confirmed by the remote scheduler")
    account = _answer("SLURM account (Enter for site default)")
    qos = _answer("SLURM QoS (Enter for site default)")
    if account:
        ident(account)
    if qos:
        ident(qos)
    project_root = absolute_posix(_answer(
        "Existing HPC research project directory (separate from AMAZONIA installation)"))
    if (project_root == remote_root or PurePosixPath(project_root) in PurePosixPath(remote_root).parents
            or PurePosixPath(remote_root) in PurePosixPath(project_root).parents):
        raise Blocked("Remote installation and scientific project directories must be separate")
    _read_remote(home, alias, ["test", "-d", project_root], label="Project directory")

    print("Enter the site-approved limits for AMAZONIA jobs on this partition.")
    print("Do not enter limits higher than your institution authorizes.")
    maximum_cpus = _positive("Maximum CPUs per job", 4, 1024)
    maximum_memory = _positive("Maximum memory per job (MB)", 8192, 16_000_000)
    maximum_minutes = _positive("Maximum walltime per job (minutes)", 120, 100_000)
    maximum_gpus = _answer("Maximum GPUs per job", "0")
    try:
        gpus = int(maximum_gpus)
    except ValueError:
        raise Blocked("GPU limit must be an integer") from None
    if not 0 <= gpus <= 256:
        raise Blocked("GPU ceiling must be between 0 and 256")
    # Reserve a small CPU-only allocation for the Remote installation.
    resources = Resources(partition, 1, min(maximum_memory, 2048),
                          min(maximum_minutes, 30), account=account, qos=qos)
    policy = {"partitions": {partition: {
        "cpus": maximum_cpus, "memory_mb": maximum_memory,
        "minutes": maximum_minutes, "gpus": gpus,
        "accounts": [account], "qos": [qos]}}}
    return {"project_root": project_root, "remote_root": remote_root,
            "resources": resources, "policy": policy}


def setup_remote(state: Path) -> int:
    """Connect, register Home SSH metadata, and submit a reviewed Remote install."""
    if not sys.stdin.isatty():
        raise Blocked("Run amazonia ssh from your own interactive terminal")
    from .storage import Store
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
            details = _installation_contract(home, profile.alias, remote_root, backend)
        except Blocked as exc:
            print("SSH connected. Remote installation not submitted: " + str(exc))
            print("Remote setup requires an approved backend, project root and resource ceilings.")
            return 1
        checkout, revision = _local_checkout()
        host = Host(profile.alias, profile.alias, details["remote_root"], revision,
                    execution_backend=backend)
        print("\nRemote installation review:")
        print("  Verified SSH host: " + profile.hostname)
        print("  AMAZONIA Remote installation path: " + host.root)
        print("  Existing research project directory: " + details["project_root"])
        print("  Git revision: " + revision)
        print("  Execution backend: " + backend)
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
        return 0
    finally:
        home.ssh_sessions.close()
