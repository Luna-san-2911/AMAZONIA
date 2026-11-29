"""Home Markdown knowledge and replay-safe import acknowledgements."""
from pathlib import Path
from itertools import islice
from .storage import Store, ident, digest, atomic_bytes, Blocked, contained


class Vault:
    def __init__(self, root: Path, store: Store):
        self.root = root.expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.store = store

    def import_update(self, update: dict) -> dict:
        key = ident(update["id"])
        project = ident(update["project"])
        content = update["text"]
        if not isinstance(content, str) or len(content.encode("utf-8")) > 200_000:
            raise ValueError("Invalid knowledge text")
        # Append-only note per update; never silently overwrite a user's note.
        payload = digest(update)
        note = contained(self.root, Path("Projects") / project / "Observations" / (key + ".md"))
        expected = (f"# Observation {key}\n\n"
                    f"Scope: {project}\n\nSource: {update.get('source', 'unknown')}\n\n"
                    f"Record digest: {payload}\n\n"
                    "Status: observation; not automatically a scientific fact.\n\n"
                    f"{content}\n").encode("utf-8")
        with self.store.transaction("memory"):
            receipt = self.store.get("memory_receipts", key)
            if receipt:
                if receipt["digest"] != payload:
                    raise Blocked("Knowledge ID collision")
                if not note.exists() or note.read_bytes() != expected:
                    raise Blocked("Previously imported note was edited or removed; reconcile before ack")
                return receipt
            if note.exists() and note.read_bytes() != expected:
                raise Blocked("Memory note conflict")
            if not note.exists():
                atomic_bytes(note, expected)
            receipt = {"id": key, "digest": payload, "note": str(note.relative_to(self.root))}
            self.store.put("memory_receipts", key, receipt)
            return receipt

    def retrieve(self, project: str, query: str = "", limit: int = 12_000) -> str:
        base = contained(self.root, Path("Projects") / ident(project))
        terms = {t.lower() for t in query.split() if len(t) > 2}
        candidates = []
        for p in sorted(islice(base.rglob("*.md"), 500)):
            if p.is_symlink() or p.stat().st_size > 200_000:
                continue
            p = contained(self.root, p)
            text = p.read_text(encoding="utf-8")
            score = sum(t in text.lower() for t in terms)
            candidates.append((score, str(p.relative_to(self.root)), text))
        candidates.sort(key=lambda x: (-x[0], x[1]))
        return "\n\n".join(f"--- {n} ---\n{t}" for _, n, t in candidates)[:limit]


def acknowledge(store: Store, receipt: dict) -> None:
    key = ident(receipt["id"])
    with store.transaction("knowledge"):
        update = store.get("knowledge_outbox", key)
        if update is None:
            old = store.get("knowledge_ack", key)
            if old != receipt:
                raise Blocked("Unknown acknowledgement")
            return
        if digest(update) != receipt["digest"]:
            raise Blocked("Acknowledgement digest mismatch")
        store.put("knowledge_ack", key, receipt)
        # Delete only the delivered update, not campaign evidence or artifacts.
        path = store.path("knowledge_outbox", key)
        path.unlink()
        from .storage import fsync_dir
        fsync_dir(path.parent)
