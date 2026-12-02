"""Home-owned, process-local SSH sessions. No authentication in the model."""
from __future__ import annotations

import getpass
import re
import shlex
import socket
import sys
import threading
import time
from dataclasses import asdict, dataclass, replace
from pathlib import Path, PurePosixPath

from .process import Result
from .storage import Blocked, Store, ident


@dataclass(frozen=True)
class SSHProfile:
    alias: str
    hostname: str
    username: str
    key: str
    auth: str
    port: int = 22
    slurm_bin: str = ""

    def __post_init__(self):
        ident(self.alias)
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.:-]{0,252}", self.hostname):
            raise ValueError("Invalid SSH hostname")
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}", self.username):
            raise ValueError("Invalid SSH username")
        if type(self.port) is not int or not 1 <= self.port <= 65535:
            raise ValueError("Invalid SSH port")
        if self.auth not in {"key", "duo"}:
            raise ValueError("Choose key or duo authentication")
        if not Path(self.key).is_absolute():
            raise ValueError("Use an absolute path to your existing private key")
        if self.slurm_bin:
            # A validated remote executable directory, not a shell snippet.
            path = PurePosixPath(self.slurm_bin)
            if (not path.is_absolute() or path == PurePosixPath("/")
                    or ".." in path.parts or ":" in self.slurm_bin
                    or any(ord(ch) < 32 or ord(ch) == 127 for ch in self.slurm_bin)):
                raise ValueError("SLURM executable directory must be an absolute POSIX path")


def setup_ssh(store: Store, *, sessions=None):
    """Register only metadata; never generate, copy or upload a private key."""
    if not sys.stdin.isatty():
        raise Blocked("SSH setup requires a human-operated terminal")
    alias = ident(input("Cluster alias: ").strip())
    existing = store.get("ssh_profiles", alias, {})
    hostname = input("SSH hostname: ").strip() or existing.get("hostname", "")
    username = input("SSH username: ").strip() or existing.get("username", "")
    port = int(input("SSH port [22]: ").strip() or existing.get("port", 22))
    default = existing.get("key", str(Path.home() / ".ssh" / "id_ed25519"))
    key = Path(input("Private key path [" + default + "]: ").strip().strip('"') or default).expanduser().resolve()
    if not key.is_file() or key.name.endswith(".pub"):
        raise Blocked("Select your existing private key file, not the .pub file")
    auth = input("Authentication (key/duo): ").strip().lower()
    profile = SSHProfile(alias, hostname, username, str(key), auth, port)
    old = store.get("ssh_profiles", alias)
    if old and old != asdict(profile):
        # Existing installations must not silently point at a different cluster.
        if any(row["host"]["ssh_alias"] == alias for row in store.items("hosts")):
            raise Blocked("This alias belongs to a registered Remote; use a new alias or migrate explicitly")
        if input("Replace this unused SSH profile? [y/N] ").strip().lower() != "y":
            raise Blocked("Profile unchanged")
    # Standalone setup cannot retain a live MFA transport after it exits.
    # Save metadata, and authenticate once inside the active chat.
    if not old and any(row["host"]["ssh_alias"] == alias for row in store.items("hosts")):
        raise Blocked("Alias already belongs to a legacy Remote; use explicit host migration")
    store.put("ssh_profiles", alias, asdict(profile))
    if sessions is not None:
        sessions.connect(alias)
        print("SSH profile saved and authenticated for this chat.")
    else:
        print("SSH profile saved (not authenticated). In chat, type /ssh-connect " + alias)
    return 0


def _known_key(profile, server_key, paramiko):
    # Read the user's existing, independently verified OpenSSH trust store.
    # No automatic enrollment or fingerprint acceptance.
    name = profile.hostname if profile.port == 22 else f"[{profile.hostname}]:{profile.port}"
    keys = paramiko.HostKeys()
    path = Path.home() / ".ssh" / "known_hosts"
    if not path.is_file():
        raise Blocked("Verify the server fingerprint using your institution's instructions and OpenSSH first")
    keys.load(str(path))
    if not keys.check(name, server_key):
        raise Blocked("SSH server host key unknown or changed; verify it independently before connecting")


def _auth(transport, profile, key, handler):
    """Use the SSH key first, then await the institution's Duo confirmation."""
    allowed = transport.auth_publickey(profile.username, key)
    if not transport.is_authenticated():
        if profile.auth != "duo" or "keyboard-interactive" not in (allowed or []):
            raise Blocked("Server requires another authentication factor; review the SSH profile")
        print("SSH key accepted for " + profile.alias + ". Duo verification required. "
              "Approve the login on your phone when prompted; AMAZONIA will wait "
              "for the SSH server to confirm authentication.",
              file=sys.stderr, flush=True)
        transport.auth_interactive(profile.username, handler)
        if transport.is_authenticated():
            print("Duo approval confirmed by the SSH server for " + profile.alias + ".",
                  file=sys.stderr, flush=True)
    if not transport.is_authenticated():
        raise Blocked("SSH authentication incomplete")


def _challenge(title, instructions, prompts):
    """Relay the verified SSH server's exact MFA challenge to the human.

    Do not parse authentication text or automatically select a Duo option.
    Institutional challenge formats change; the operator chooses explicitly,
    and the SSH transport independently confirms success.
    """
    def clean(value):
        return "".join(c for c in str(value) if c in (chr(10), chr(9)) or 32 <= ord(c) < 127)[:2000]

    notice = clean(title) + chr(10) + clean(instructions)
    if title or instructions:
        print(notice, file=sys.stderr, flush=True)
    answers = []
    for question, echo in prompts:
        prompt = clean(question)
        # Some sites label keyboard-interactive prompts as echo=False;
        # always delegate to the user without guessing a challenge response.
        answers.append(input(prompt) if echo else getpass.getpass(prompt))
    return answers


def open_transport(profile: SSHProfile):
    if not sys.stdin.isatty():
        raise Blocked("Open an SSH session from a human-operated AMAZONIA chat")
    try:
        import paramiko
    except ImportError as exc:
        raise Blocked("Install the Home agent dependencies (Paramiko required)") from exc
    sock = socket.create_connection((profile.hostname, profile.port), timeout=15)
    transport = None
    try:
        transport = paramiko.Transport(sock)
        transport.banner_timeout = 30
        transport.auth_timeout = 180
        transport.start_client(timeout=30)
        _known_key(profile, transport.get_remote_server_key(), paramiko)
        try:
            key = paramiko.PKey.from_path(profile.key)
        except (TypeError, paramiko.PasswordRequiredException):
            # cryptography may report encrypted keys as TypeError.
            secret = getpass.getpass("SSH key passphrase: ")
            key = paramiko.PKey.from_path(profile.key, secret.encode("utf-8"))
        if not key.can_sign():
            raise Blocked("The selected key cannot authenticate")
        _auth(transport, profile, key, _challenge)
        return transport
    except BaseException:
        if transport is not None:
            transport.close()
        else:
            sock.close()
        raise


def _execute(transport, argv, data, timeout, limit):
    """One bounded command channel, separate from authentication. No PTY."""
    deadline = time.monotonic() + timeout
    channel = transport.open_session(timeout=min(timeout, 20))
    channel.settimeout(min(timeout, 20))
    output, errors = bytearray(), bytearray()
    try:
        channel.exec_command(shlex.join(argv))
        # Upload concurrently with draining output so a server cannot deadlock
        # both SSH windows. RPC receiver consumes bounded data then responds.
        failure = []
        def send():
            try:
                if data is not None:
                    channel.sendall(data.encode("utf-8"))
                channel.shutdown_write()
            except Exception as exc:
                failure.append(exc)
        sender = threading.Thread(target=send, daemon=True)
        sender.start()
        while True:
            if time.monotonic() >= deadline:
                raise Blocked("SSH channel timed out; reconcile before retry")
            for ready, read, target in (
                (channel.recv_ready, channel.recv, output),
                (channel.recv_stderr_ready, channel.recv_stderr, errors),
            ):
                if ready():
                    target.extend(read(32768))
                    if len(target) > limit:
                        raise Blocked("SSH command output exceeded limit; reconcile before retry")
            if failure:
                raise Blocked("SSH channel write unconfirmed; reconcile before retry")
            if (channel.exit_status_ready() and (channel.closed or channel.eof_received)
                    and not channel.recv_ready() and not channel.recv_stderr_ready()
                    and not sender.is_alive()):
                code = channel.recv_exit_status()
                if code < 0:
                    raise Blocked("SSH command exit status missing; reconcile before retry")
                return Result(code, output.decode("utf-8", errors="replace"),
                              errors.decode("utf-8", errors="replace"))
            if not transport.is_active():
                raise Blocked("SSH connection lost; reconcile before retry")
            time.sleep(0.02)
    finally:
        channel.close()


class SSHSessions:
    """Explicit connect/disconnect, one authenticated transport per alias.

    No authentication from tools, no automatic reconnect or new Duo prompts.
    Keys and challenge responses are never persisted or returned to the model.
    """
    def __init__(self, store: Store, *, opener=open_transport, executor=_execute):
        self.store = store
        self.opener = opener
        self.executor = executor
        self.sessions = {}

    def profile(self, alias):
        row = self.store.get("ssh_profiles", ident(alias))
        return SSHProfile(**row) if row else None

    def connect_profile(self, profile):
        self.disconnect(profile.alias)
        try:
            transport = self.opener(profile)
        except Exception as exc:
            # Do not propagate authentication responses/provider diagnostics.
            if isinstance(exc, Blocked):
                raise
            raise Blocked("SSH authentication/connection failed; review the key, host trust and MFA") from exc
        self.sessions[profile.alias] = (profile, transport)

    def connect(self, alias):
        profile = self.profile(alias)
        if not profile:
            raise Blocked("Run amazonia ssh to register this connection first")
        current = self.sessions.get(alias)
        if current and current[0] == profile and current[1].is_active() and current[1].is_authenticated():
            return
        self.connect_profile(profile)
        try:
            reply = self.request(alias, ["whoami"])
            if reply.code or reply.stdout.strip() != profile.username:
                raise Blocked("SSH user verification failed")
        except BaseException:
            self.disconnect(alias)
            raise

    def set_slurm_bin(self, alias: str, directory: str) -> SSHProfile:
        """Save an operator-supplied, already verified SLURM directory.

        Only the executable search path changes. Reuse the authenticated
        transport without a second key login; never modify an installed
        Remote's executable identity without a separate migration.
        """
        profile = self.profile(alias)
        if profile is None:
            raise Blocked("Unknown SSH connection")
        updated = replace(profile, slurm_bin=directory)
        if updated == profile:
            return profile
        for row in self.store.items("hosts"):
            if row.get("host", {}).get("ssh_alias") == alias:
                raise Blocked("An installed Remote cannot change its SLURM path during onboarding")
        current = self.sessions.get(alias)
        if current is None or current[0] != profile:
            raise Blocked("Cannot update SLURM path without the verified SSH session")
        self.store.put("ssh_profiles", alias, asdict(updated))
        self.sessions[alias] = (updated, current[1])
        return updated

    def inventory(self):
        rows = []
        for raw in self.store.items("ssh_profiles"):
            profile = SSHProfile(**raw)
            current = self.sessions.get(profile.alias)
            active = bool(current and current[0] == profile and current[1].is_active()
                          and current[1].is_authenticated())
            rows.append({"alias": profile.alias, "hostname": profile.hostname,
                         "username": profile.username, "port": profile.port,
                         "auth": profile.auth, "slurm_bin": profile.slurm_bin,
                         "connected": active})
        return rows

    def disconnect(self, alias):
        old = self.sessions.pop(alias, None)
        if old:
            old[1].close()

    def close(self):
        for alias in list(self.sessions):
            self.disconnect(alias)

    def request(self, alias, argv, data=None, *, timeout=60, limit=2_000_000, profile=None):
        profile = profile or self.profile(alias)
        current = self.sessions.get(alias)
        if (not current or current[0] != profile or not current[1].is_active()
                or not current[1].is_authenticated()):
            self.disconnect(alias)
            raise Blocked("SSH session unavailable. Type /ssh-connect " + alias +
                          " in chat; existing Slurm jobs may still be running")
        try:
            if profile.slurm_bin:
                # SSH servers frequently omit Lmod/Spack initialization for
                # non-interactive commands. Add the operator-verified bin to
                # the inherited PATH for *all* Remote RPC/Slurm commands.
                # This also propagates to sbatch's exported job environment.
                # Only a constant shell program is executed; all arguments
                # are individually quoted by _execute, never interpolated.
                argv = ["sh", "-c", 'PATH="$1:$PATH"; export PATH; shift; exec "$@"',
                        "amazonia-path", profile.slurm_bin, *argv]
            return self.executor(current[1], argv, data, timeout, limit)
        except Exception as exc:
            self.disconnect(alias)
            raise Blocked("SSH operation unconfirmed; reconnect and reconcile before retry") from exc
