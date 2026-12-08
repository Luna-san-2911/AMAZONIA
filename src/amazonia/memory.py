"""Home Markdown knowledge and replay-safe import acknowledgements."""
from pathlib import Path, PurePosixPath
from itertools import islice
from .storage import Store, ident, digest, atomic_bytes, Blocked, contained


class Vault:
    def __init__(self, root: Path, store: Store):
        self.root = root.expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.store = store

    def note_path(self, relative: str | Path) -> Path:
        """Resolve a vault-relative path without following links between projects."""
        relative = Path(relative)
        if relative.is_absolute() or relative.drive or ".." in relative.parts:
            raise Blocked("Invalid vault-relative path")
        current = self.root
        for part in relative.parts:
            current /= part
            try:
                info = current.lstat()
            except FileNotFoundError:
                break
            if current.is_symlink() or getattr(info, "st_file_attributes", 0) & 0x400:
                raise Blocked("Vault path cannot follow a symlink or reparse point")
        return contained(self.root, relative)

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
        note = self.note_path(relative)
        def header(observation_id, record_digest):
            return (f"# Observation {observation_id}\n\nScope: {project}\n\n"
                    f"Source: {update.get('source', 'unknown')}\n\nRecord digest: {record_digest}\n\n")

        body = "Status: observation; not automatically a scientific fact.\n\n" + content + "\n"
        original = (header(key, payload) + body).encode("utf-8")
        content_key = "o-" + digest([project, content, update.get("source", "unknown"),
                                    update.get("outcome"), update.get("campaign")])[:40]
        with self.store.transaction("memory"):
            earlier = self.store.get("memory_content_index", content_key)
            alternate = original
            if earlier and earlier["id"] != key:
                previous = self.note_path(earlier["note"])
                source_receipt = self.store.get("memory_receipts", earlier["id"], {})
                expected = (header(earlier["id"], source_receipt.get("digest")) + body).encode("utf-8")
                if (source_receipt.get("note", "").replace("\\", "/") != earlier["note"].replace("\\", "/")
                        or not previous.is_file() or previous.stat().st_size != len(expected)
                        or previous.read_bytes() != expected):
                    raise Blocked("Previously consolidated knowledge requires reconciliation")
                alternate = (header(key, payload) +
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
                if not earlier and note.read_bytes() == original:
                    self.store.put("memory_content_index", content_key,
                                   {"id": key, "note": relative.as_posix()})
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

        Browse catalog pages, explicitly search for literal text, or request
        path:<vault-relative Markdown path> to inspect one source in detail.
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
            file = self.note_path(relative)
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
            status = self.note_path(base.relative_to(self.root) / "_AMAZONIA" / "Status.md")
            if status.is_file() and status.stat().st_size <= 200_000:
                selected.append(("Source: " + status.relative_to(self.root).as_posix() +
                                 "\n" + status.read_text(encoding="utf-8")[:min(1100, limit // 2)]))
            observations = self.note_path(base.relative_to(self.root) / "Observations")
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

        if not base.exists():
            return ""
        catalog = query == "catalog" or query.startswith("catalog:")
        offset = 0
        if query.startswith("catalog:"):
            page = query[len("catalog:"):]
            if not page.isascii() or not page.isdecimal() or len(page) > 6:
                raise ValueError("Expected a nonnegative catalog offset")
            offset = int(page)
        literal = query.strip().casefold()
        results = []
        seen = 0
        next_offset = None
        for path in sorted(islice(base.rglob("*.md"), 500)):
            if path.is_symlink() or not path.is_file() or path.stat().st_size > 200_000:
                continue
            path = self.note_path(path.relative_to(self.root))
            if any(part.lower() in {"archive", "archived"} for part in path.relative_to(base).parts):
                continue
            content = path.read_text(encoding="utf-8")
            front = content[:600].casefold()
            if "status: archived" in front or "status: superseded" in front:
                continue
            label = path.relative_to(self.root).as_posix()
            if catalog:
                if seen < offset:
                    seen += 1
                    continue
                excerpt = content[:480]
            else:
                # Literal search is a model-chosen lookup, not a relevance
                # classifier. No tokenization, ranking, or inferred synonyms.
                if literal not in content.casefold() and literal not in label.casefold():
                    continue
                lines = content.splitlines()
                first = next((i for i, line in enumerate(lines)
                              if literal in line.casefold()), 0)
                excerpt = "\n".join(lines[max(0, first - 1):first + 9])[:900]
            item = "Source: " + label + "\n" + excerpt
            remaining = limit - sum(len(row) + 2 for row in results)
            if catalog:
                remaining -= 76  # reserve continuation text
                if len(item) > remaining:
                    if not results:
                        if remaining <= len("Source: ") + len(label):
                            raise Blocked("Catalog source path exceeds response budget")
                        results.append(item[:remaining])
                        seen += 1
                    next_offset = seen
                    break
                results.append(item)
                seen += 1
            else:
                if len(item) > remaining or len(results) >= 6:
                    break
                results.append(item)
        if catalog:
            if next_offset is not None:
                results.append("Next page: query=catalog:" + str(next_offset))
            else:
                results.append("End of bounded catalog (up to 500 candidate notes).")
        return "\n\n".join(results)[:limit]

    def retrieve(self, project: str, query: str = "", limit: int = 12_000) -> str:
        """Read one project's evidence and notes, never another project's raw data."""
        root = self.note_path(Path("Projects") / ident(project))
        return self._search(root, query, limit)

    def recall_shared(self, query: str, limit: int = 4000) -> str:
        """Discover cross-project technical evidence, not private project notes.

        This does not transfer scientific-method authority or generalize a
        biological result. Inspect the referenced project's receipts before reuse.
        """
        root = self.note_path(Path("Knowledge"))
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
