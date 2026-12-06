"""Home Markdown knowledge and replay-safe import acknowledgements."""
from pathlib import Path, PurePosixPath
from itertools import islice
import re
from .storage import Store, ident, digest, atomic_bytes, Blocked, contained


class Vault:
    def __init__(self, root: Path, store: Store):
        self.root = root.expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.store = store

    def import_update(self, update: dict) -> dict:
        """Import once, keeping distinct receipts while consolidating duplicates.

        Exact duplicate observations get a short reference note instead of
        another full copy. The original evidence remains in its project folder;
        no biological assertion is silently promoted to reusable guidance.
        """
        key = ident(update["id"])
        project = ident(update["project"])
        content = update["text"]
        if not isinstance(content, str) or len(content.encode("utf-8")) > 200_000:
            raise ValueError("Invalid knowledge text")
        payload = digest(update)
        relative = Path("Projects") / project / "Observations" / (key + ".md")
        note = contained(self.root, relative)
        header = (f"# Observation {key}\n\n"
                  f"Scope: {project}\n\nSource: {update.get('source', 'unknown')}\n\n"
                  f"Record digest: {payload}\n\n")
        original = (header + "Status: observation; not automatically a scientific fact.\n\n"
                    + content + "\n").encode("utf-8")
        content_key = "o-" + digest([project, content, update.get("source", "unknown"),
                                    update.get("outcome"), update.get("campaign")])[:40]
        with self.store.transaction("memory"):
            earlier = self.store.get("memory_content_index", content_key)
            alternate = original
            if earlier and earlier["id"] != key:
                previous = contained(self.root, earlier["note"])
                if not previous.is_file() or previous.is_symlink():
                    raise Blocked("Previously consolidated knowledge requires reconciliation")
                alternate = (header +
                             "Status: duplicate observation; not a scientific fact.\n\n"
                             "Duplicate of: [[" + str(earlier["note"]).replace("\\", "/").removesuffix(".md") +
                             "]]\n").encode("utf-8")
            receipt = self.store.get("memory_receipts", key)
            if receipt:
                if receipt["digest"] != payload:
                    raise Blocked("Knowledge ID collision")
                # Accept the original representation for pre-index legacy notes.
                if not note.exists() or note.read_bytes() not in {original, alternate}:
                    raise Blocked("Previously imported note was edited or removed; reconcile before ack")
                return receipt
            if note.exists() and note.read_bytes() != alternate:
                raise Blocked("Memory note conflict")
            if not note.exists():
                atomic_bytes(note, alternate)
            receipt = {"id": key, "digest": payload, "note": relative.as_posix()}
            self.store.put("memory_receipts", key, receipt)
            if not earlier:
                self.store.put("memory_content_index", content_key,
                               {"id": key, "note": relative.as_posix()})
            return receipt

    def _search(self, base: Path, query: str, limit: int) -> str:
        """Progressive, source-labeled retrieval; never inject a whole vault.

        Query by terms for short excerpts, or explicitly request path:<vault
        relative Markdown path> to inspect one matched source in more detail.
        Search is scoped to the given project or the shared Knowledge folder.
        """
        if not isinstance(query, str) or len(query) > 2000:
            raise ValueError("Provide a bounded memory query")
        if type(limit) is not int or not 100 <= limit <= 12000:
            raise ValueError("Invalid memory response limit")
        if query.startswith("path:"):
            name = query[5:].strip().replace("\\", "/")
            relative = PurePosixPath(name)
            if (not name or relative.is_absolute() or
                    any(part in {".", ".."} or "\\" in part or ":" in part
                        for part in relative.parts) or
                    not name.endswith(".md")):
                raise Blocked("Invalid vault memory path")
            candidate = self.root.joinpath(*relative.parts)
            if candidate.is_symlink():
                raise Blocked("Do not follow a linked memory note")
            file = contained(self.root, candidate)
            if base not in file.parents or not file.is_file():
                raise Blocked("Memory source is outside the permitted scope")
            if file.stat().st_size > 200_000:
                raise Blocked("Memory source exceeds safe reading size")
            content = file.read_text(encoding="utf-8")
            prefix = "Source: " + file.relative_to(self.root).as_posix() + "\n"
            return (prefix + content)[:limit]

        # Keep existing no-query project continuity without dumping the vault:
        # current status and at most two latest non-duplicate observations.
        # Shared knowledge always requires an explicit search.
        if not query.strip():
            if base.name == "Knowledge":
                return ""
            selected = []
            status = base / "_AMAZONIA" / "Status.md"
            if status.is_file() and not status.is_symlink():
                selected.append(("Source: " + status.relative_to(self.root).as_posix() +
                                 "\n" + status.read_text(encoding="utf-8")[:min(1100, limit // 2)]))
            observations = base / "Observations"
            if observations.is_dir():
                candidates = sorted(
                    (p for p in observations.glob("*.md") if p.is_file() and
                     not p.is_symlink() and p.stat().st_size <= 200_000),
                    key=lambda p: (p.stat().st_mtime_ns, str(p)), reverse=True)
                for p in candidates:
                    if len(selected) >= 3:
                        break
                    content = p.read_text(encoding="utf-8")
                    if "Status: duplicate observation" in content:
                        continue
                    selected.append("Source: " + p.relative_to(self.root).as_posix() +
                                    "\n" + content[:800])
            return "\n\n".join(selected)[:limit]

        terms = set(re.findall(r"[a-z0-9_]{3,}", query.casefold()))
        terms -= {"the", "and", "for", "with", "from", "that", "this"}
        if not terms or not base.exists():
            return ""
        ranked = []
        for path in sorted(islice(base.rglob("*.md"), 500)):
            if path.is_symlink() or not path.is_file() or path.stat().st_size > 200_000:
                continue
            path = contained(self.root, path)
            if any(part.lower() in {"archive", "archived"} for part in path.relative_to(base).parts):
                continue
            content = path.read_text(encoding="utf-8")
            front = content[:600].casefold()
            if "status: archived" in front or "status: superseded" in front:
                continue
            label = path.relative_to(self.root).as_posix()
            matches = sum(term in content.casefold() for term in terms)
            score = matches + 4 * sum(term in label.casefold() for term in terms)
            if score <= 0:
                continue
            lines = content.splitlines()
            first = next((i for i, line in enumerate(lines)
                          if any(term in line.casefold() for term in terms)), 0)
            # Show the relevant passage, not 200 KB of observations or logs.
            excerpt = "\n".join(lines[max(0, first - 1):first + 9])[:900]
            ranked.append((-score, label, excerpt))
        ranked.sort()
        results = []
        for _, path, excerpt in ranked[:6]:
            item = "Source: " + path + "\n" + excerpt
            if sum(len(row) + 2 for row in results) + len(item) > limit:
                break
            results.append(item)
        return "\n\n".join(results)

    def retrieve(self, project: str, query: str = "", limit: int = 12_000) -> str:
        """Read one project's evidence and notes, never another project's raw data."""
        root = contained(self.root, Path("Projects") / ident(project))
        return self._search(root, query, limit)

    def recall_shared(self, query: str, limit: int = 4000) -> str:
        """Discover cross-project technical evidence, not private project notes.

        This does not transfer scientific-method authority or generalize a
        biological result. Inspect the referenced project's receipts before reuse.
        """
        root = contained(self.root, Path("Knowledge"))
        return self._search(root, query, limit)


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
