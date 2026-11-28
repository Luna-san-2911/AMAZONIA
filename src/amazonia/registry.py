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
        path = self.path(rec["path"])
        if not path.is_file() or checksum(path) != rec["sha256"]:
            raise Blocked(f"Artifact has changed: {key}")
        return rec

    def reserve(self, campaign: Campaign) -> dict:
        """Reserve a private output workspace and immutable registered inputs."""
        with self.store.transaction():
            old = self.store.get("reservations", campaign.id)
            if old:
                if old["fingerprint"] != campaign.fingerprint:
                    raise Blocked("Campaign identity already reserved for different contract")
                return old
            workspace = self.path(campaign.workspace)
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
            path = contained(self.path(campaign.workspace), path)
            if not path.is_file() or path.is_symlink():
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
