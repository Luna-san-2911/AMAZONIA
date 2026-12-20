"""Host-local coordination and conservative artifact reservations."""
from __future__ import annotations
from pathlib import Path
from .storage import Blocked, Store, checksum, contained, ident
from .models import Campaign


def overlap(a: Path, b: Path) -> bool:
    return a == b or a in b.parents or b in a.parents


class Registry:
    def __init__(self, store: Store, allowed_roots: list[str]):
        self.store = store
        self.roots = [Path(x).resolve(strict=True) for x in allowed_roots]
        if not self.roots:
            raise Blocked("No authorized project roots")

    def path(self, value: str) -> Path:
        for root in self.roots:
            try:
                return contained(root, value)
            except Blocked:
                continue
        raise Blocked("Path outside all authorized project roots")

    def artifact(self, key: str) -> dict:
        rec = self.store.get("artifacts", ident(key))
        if not rec:
            raise Blocked(f"Unknown artifact: {key}")
        producer = rec.get("campaign")
        if producer:
            state = self.store.get("states", producer)
            acceptance = self.store.get("acceptances", producer)
            if (not state or state.get("status") != "technical_complete"
                    or not acceptance or acceptance.get("fingerprint") != state.get("fingerprint")
                    or key not in acceptance.get("artifacts", [])):
                raise Blocked(f"Artifact is not scientifically accepted: {key}")
        path = self.path(rec["path"])
        if not path.is_file() or checksum(path) != rec["sha256"]:
            raise Blocked(f"Artifact has changed: {key}")
        return rec

    def register_external(self, key: str, path: str, expected_sha256: str | None,
                          *, source_job: str) -> dict:
        """Hash a read-only scientific input during an authorized compute job.

        This method is not exposed to Home or login-node RPC. Rechecking the
        SHA256 at consumption detects source data modified after registration.
        """
        import stat
        from .execution import identity
        from .slurm import job_id
        current, _ = identity(self.store)
        if not current:
            raise Blocked("External input hashing requires a compute allocation")
        if job_id(current) != job_id(source_job):
            raise Blocked("Input job identity mismatch")
        key = ident(key)
        if key.startswith("a-"):
            raise Blocked("Reserved published-artifact namespace")
        raw = Path(path)
        if raw.is_symlink():
            raise Blocked("Input symlinks are not immutable sources")
        canonical = self.path(path)
        if not canonical.is_file() or canonical.is_symlink():
            raise Blocked("External source must be an ordinary file")
        for reservation in self.store.items("reservations"):
            if overlap(canonical, Path(reservation["workspace"])):
                raise Blocked("Do not import from campaign workspaces")
        before = canonical.stat()
        if not stat.S_ISREG(before.st_mode):
            raise Blocked("External source must be a regular file")
        value = checksum(canonical)
        after = canonical.stat()
        if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns,
            before.st_ctime_ns) != (after.st_dev, after.st_ino, after.st_size,
                                   after.st_mtime_ns, after.st_ctime_ns):
            raise Blocked("File was modified during SHA256 hashing")
        if expected_sha256 is not None and expected_sha256 != value:
            raise Blocked("External source hash differs from approved hash")
        record = {"id": key, "path": str(canonical), "sha256": value,
                  "size": after.st_size, "source": "external",
                  "registered_job": source_job}
        with self.store.transaction():
            old = self.store.get("artifacts", key)
            if old is not None and old != record:
                raise Blocked("Immutable source ID already registered")
            if not old:
                self.store.put("artifacts", key, record)
        return record

    def reserve(self, campaign: Campaign) -> dict:
        """Reserve a private output workspace and immutable registered inputs."""
        with self.store.transaction():
            old = self.store.get("reservations", campaign.id)
            if old:
                if old["fingerprint"] != campaign.fingerprint:
                    raise Blocked("Campaign identity already reserved for different contract")
                return old
            workspace = self.path(campaign.workspace)
            # Published outputs remain protected after a campaign releases its lease.
            for artifact in self.store.items("artifacts"):
                if overlap(workspace, Path(artifact["path"])):
                    raise Blocked("Output workspace overlaps a published artifact")
            if workspace in self.roots:
                raise Blocked("Campaign must use a dedicated subdirectory")
            reads = [self.artifact(k)["path"] for k in campaign.input_artifacts]
            for read in reads:
                if overlap(workspace, Path(read)):
                    raise Blocked("Output workspace overlaps an input")
            for other in self.store.items("reservations"):
                if other.get("released"):
                    continue
                if (overlap(workspace, Path(other["workspace"]))
                    or any(overlap(workspace, Path(p)) for p in other["reads"])
                    or any(overlap(Path(p), Path(other["workspace"])) for p in reads)):
                    raise Blocked(f"Workspace conflicts with campaign {other['campaign']}")
            if workspace.exists() and any(workspace.iterdir()):
                raise Blocked("Workspace is not empty; choose a new run directory")
            workspace.mkdir(parents=True, exist_ok=True)
            rec = {"campaign": campaign.id, "fingerprint": campaign.fingerprint,
                   "workspace": str(workspace), "reads": reads, "released": False}
            self.store.put("reservations", campaign.id, rec)
            return rec

    def publish(self, campaign: Campaign, key: str, path: Path) -> dict:
        with self.store.transaction():
            if path.is_symlink():
                raise Blocked("Symlink outputs are not publishable")
            path = contained(self.path(campaign.workspace), path)
            if not path.is_file():
                raise Blocked("Expected regular artifact")
            rec = {"id": ident(key), "path": str(path), "sha256": checksum(path),
                   "size": path.stat().st_size, "campaign": campaign.id}
            old = self.store.get("artifacts", key)
            if old and old != rec:
                raise Blocked("Immutable artifact identifier already exists")
            self.store.put("artifacts", key, rec)
            return rec

    def release(self, campaign: Campaign, *, verified_terminal: bool) -> None:
        if not verified_terminal:
            raise Blocked("Cannot release while jobs may be active")
        with self.store.transaction():
            rec = self.store.get("reservations", campaign.id)
            if rec:
                rec["released"] = True
                self.store.put("reservations", campaign.id, rec)
