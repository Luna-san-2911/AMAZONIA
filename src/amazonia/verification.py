"""Home-owned verification records. A saved observation is never a live login."""
from __future__ import annotations

from dataclasses import asdict
from time import time

from .resume_rules import ssh_unfinished
from .ssh_sessions import SSHCheckFailed
from .storage import Blocked, digest, ident


_LAST_VERIFIED = {
    "dns": "saved_profile", "tcp": "saved_profile", "handshake": "tcp",
    "host_key": "handshake", "authentication": "host_key", "remote_user": "authentication",
    "remote_readiness": "remote_user",
}

_RECOVERY = {
    "connection_timeout": "Restore network or VPN access, then resume the saved check.",
    "unreachable": "Restore network or VPN access, then resume the saved check.",
    "dns_failed": "Check the saved hostname and DNS, then resume the saved check.",
    "connection_refused": "Check the SSH service and saved port, then resume the saved check.",
    "trust_store_missing": "Verify and enroll the institution's host key through OpenSSH first.",
    "trust_store_unreadable": "Check the local OpenSSH known_hosts file before reconnecting.",
    "host_key_unverified": "Verify the host key independently before reconnecting.",
    "profile_missing": "Set up the saved SSH profile with amazonia ssh.",
    "profile_changed": "Review the changed profile and start a fresh check with /ssh-connect.",
    "terminal_required": "Resume from an interactive terminal for authentication.",
    "dependency_missing": "Install the Home agent dependencies before resuming.",
    "session_unavailable": "Resume interactively to authenticate the saved profile again.",
    "channel_unconfirmed": "Resume interactively to reconnect and repeat the read-only check.",
    "no_remote": "Run amazonia ssh to review and install a Remote for this profile.",
    "revision_mismatch": "Review the pinned Remote revision and explicitly approve a deployment migration if needed.",
    "protocol_mismatch": "Review the Home and Remote versions before any deployment migration.",
    "authority_mismatch": "Check the Remote registration and its Home headquarters identity.",
    "schema_mismatch": "Review the Remote state schema and migration procedure.",
    "discovery_pending": "Check installer progress, then resume when Remote discovery has completed.",
    "bootstrap_failed": "Inspect the existing installer job's failure before considering a reinstall.",
}


def remote_observations(home, *, alias=None, host_id=None):
    """Read registered Remote status through the existing pinned RPC checks."""
    observations = []
    for row in home.hosts(ssh_alias=alias, host_id=host_id):
        observation = {"host": row["host"], "expected_revision": row["revision"],
                       "installation": row["installation"], "ready": False}
        if row["reachable"]:
            observation.update(verified_revision=row["revision"],
                               discovery_observed_at=row["status"]["profile_observed_at"],
                               ready=row["installation"] == "ready")
            if row.get("resource_enforcement"):
                observation["resource_enforcement"] = row["resource_enforcement"]
        if not observation["ready"]:
            reason = row.get("check_reason", "installation_unverified")
            if row["installation"] == "bootstrap_failed" and reason in {
                    "discovery_pending", "rpc_exit", "status_unconfirmed"}:
                reason = "bootstrap_failed"
            observation["reason"] = reason
            if row.get("bootstrap_job_id"):
                observation["installer_job"] = row["bootstrap_job_id"]
            if row.get("bootstrap_accounting"):
                observation["installer_state"] = row["bootstrap_accounting"]["state"]
        observations.append(observation)
    return observations


def verification_status(home, session):
    receipt = home.store.get("ssh_verification", ident(session))
    if receipt is None:
        return None
    return _status_view(home, receipt)


def _status_view(home, receipt):
    view = dict(receipt)
    view.pop("profile_binding")
    view["connected_now"] = home.ssh_sessions.is_connected(receipt["alias"])
    return view


def verify_ssh(home, session, alias, *, resume=False, progress=None):
    """Check one profile interactively, persisting intent before opening SSH."""
    alias = ident(alias)
    previous = home.store.get("ssh_verification", ident(session), {}) if session is not None else {}
    if resume and (previous.get("alias") != alias or not ssh_unfinished(previous)):
        raise Blocked("No unfinished SSH verification for this profile")
    profile = home.ssh_sessions.profile(alias)
    binding = digest(asdict(profile)) if profile else None
    history = []
    if resume:
        history = [*previous.get("history", [])[-3:],
                   {key: previous[key] for key in ("attempts", "status", "stage", "reason", "observed_at")
                    if key in previous}]
    receipt = {"alias": alias, "profile_binding": binding, "status": "running", "history": history,
               "stage": "connection", "last_verified_stage": "saved_profile" if profile else None,
               "attempts": previous["attempts"] + 1 if resume else 1, "hosts": []}

    def save(**outcome):
        from .outcomes import ssh_record
        receipt.update(outcome, observed_at=time())
        receipt["verification"] = ssh_record(receipt)
        if session is not None:
            home.store.put("ssh_verification", session, receipt)

    def block(stage, reason):
        next_step = _RECOVERY.get(reason)
        if next_step is None:
            if stage in {"authentication", "remote_user"}:
                next_step = "Review the saved user, key and required login factor, then resume interactively."
            elif stage == "remote_readiness":
                next_step = "Inspect Remote status or existing installer accounting, then resume the check."
            else:
                next_step = "Review the SSH connection settings, then resume the saved check."
        save(status="blocked", stage=stage, reason=reason, next_step=next_step,
             last_verified_stage=_LAST_VERIFIED.get(stage, receipt["last_verified_stage"]))

    if resume and previous.get("profile_binding") != binding:
        receipt["profile_binding"] = previous.get("profile_binding")
        block("profile", "profile_changed")
        return _status_view(home, receipt)

    save()
    try:
        if progress:
            progress("connection", alias)
        home.ssh_sessions.connect(alias)
        save(stage="remote_readiness", last_verified_stage="remote_user")
        if progress:
            progress("remote_readiness", alias)
        hosts = remote_observations(home, alias=alias)
        receipt["hosts"] = hosts
        blocked = next((host for host in hosts if not host["ready"]), None)
        if not hosts or blocked:
            reason = blocked["reason"] if blocked else "no_remote"
            block("remote_readiness", reason)
        else:
            save(status="verified", last_verified_stage="remote_readiness")
    except SSHCheckFailed as exc:
        block(exc.stage, exc.reason)
    except (Blocked, OSError):
        block(receipt["stage"], "status_unconfirmed")
    return _status_view(home, receipt)


def describe_ssh_verification(receipt):
    lines = []
    for host in receipt["hosts"]:
        host_id = host["host"]
        if host["ready"]:
            lines.append(f"Remote {host_id} is ready. Its pinned installation and discovery profile are verified.")
            if host.get("resource_enforcement") == "advisory":
                lines.append("tmux CPU and memory reservations apply at admission. This host profile uses advisory limits.")
            elif host.get("resource_enforcement") == "systemd":
                lines.append("tmux jobs require verified systemd CPU and memory limits before starting.")
        else:
            reason = host["reason"].replace("_", " ")
            lines.append(f"Remote {host_id} readiness is unverified ({host['installation']}, {reason}).")
            if host.get("installer_state"):
                lines.append(f"Installer job {host['installer_job']} reports {host['installer_state']}.")
    if receipt.get("reason") == "no_remote":
        lines.append(f"No AMAZONIA Remote is registered for SSH profile {receipt['alias']}.")
    if receipt["status"] == "blocked":
        stage = receipt["stage"].replace("_", " ")
        reason = receipt["reason"].replace("_", " ")
        last = (receipt["last_verified_stage"] or "none").replace("_", " ")
        lines.extend([f"Blocked at {stage} ({reason}). Last verified stage: {last}.", receipt["next_step"]])
    return lines
