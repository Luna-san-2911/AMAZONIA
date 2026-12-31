"""Home Markdown knowledge and replay-safe import acknowledgements."""
import os
import stat
from pathlib import Path, PurePosixPath
from itertools import islice
from .memory_index import RankedNotes, note_links
from .storage import Store, ident, digest, atomic_bytes, Blocked, contained

NOTE_SCAN_PAGE = 500


def _managed_memory(base, path):
    parts = path.relative_to(base).parts
    return tuple(part.casefold() for part in parts[:2]) == ("_amazonia", "memory")


def _note_candidates(base):
    for directory, dirs, files in os.walk(base):
        root = Path(directory)
        eligible = []
        for name in sorted(dirs):
            if name.casefold() in {"archive", "archived"} or _managed_memory(base, root / name):
                continue
            try:
                info = (root / name).lstat()
            except FileNotFoundError:
                continue
            if stat.S_ISDIR(info.st_mode) and not getattr(info, "st_file_attributes", 0) & 0x400:
                eligible.append(name)
        dirs[:] = eligible
        yield from (root / name for name in sorted(files) if name.endswith(".md"))


class Vault:
    def __init__(self, root: Path, store: Store):
        self.root = root.expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.store = store
        self._ranked_notes = RankedNotes()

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
        if not isinstance(query, str) or len(query) > 2020:
            raise ValueError("Provide a bounded memory query")
        if type(limit) is not int or not 100 <= limit <= 12000:
            raise ValueError("Invalid memory response limit")
        if query.startswith("links:"):
            return note_links(self, base, query.removeprefix("links:").strip(), _note_candidates(base), limit)
        if query.startswith("rank:"):
            terms = query.removeprefix("rank:").strip()
            ranked = self._ranked_notes.search(self, base, _note_candidates(base), terms, limit)
            if ranked is not None:
                return ranked
            return ("Ranked search unavailable. Literal matches follow.\n\n" +
                    self._search(base, "search:0:" + terms[:2000], max(100, limit - 52)))[:limit]
        if query.startswith("path:"):
            name = query[5:].strip().replace("\\", "/")
            relative = PurePosixPath(name)
            if (not name or relative.is_absolute() or
                    any(part in {".", ".."} or "\\" in part or ":" in part
                        for part in relative.parts) or
                    not name.endswith(".md")):
                raise Blocked("Invalid vault memory path")
            file = self.note_path(relative)
            if base not in file.parents or _managed_memory(base, file) or not file.is_file():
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
            page = query.removeprefix("catalog:")
        elif query.startswith("search:"):
            page, _, query = query.removeprefix("search:").partition(":")
            if not query.strip():
                raise ValueError("Provide literal text for the search page")
        else:
            page = "0"
        if len(query) > 2000:
            raise ValueError("Provide a bounded memory query")
        if page != "0":
            if not page.isascii() or not page.isdecimal() or len(page) > 6:
                raise ValueError("Expected a nonnegative memory page offset")
            offset = int(page)
        literal = query.strip().casefold()
        results = []
        next_offset = None
        candidates = islice(_note_candidates(base), offset, offset + NOTE_SCAN_PAGE + 1)
        for index, path in enumerate(candidates, start=offset):
            if index == offset + NOTE_SCAN_PAGE:
                next_offset = index
                break
            try:
                if path.is_symlink() or not path.is_file() or path.stat().st_size > 200_000:
                    continue
                path = self.note_path(path.relative_to(self.root))
                content = path.read_text(encoding="utf-8")
            except FileNotFoundError:
                continue
            front = content[:600].casefold()
            if "status: archived" in front or "status: superseded" in front:
                continue
            label = path.relative_to(self.root).as_posix()
            if catalog:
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
            remaining = limit - sum(len(row) + 2 for row in results) - 64
            if len(item) > remaining or (not catalog and len(results) >= 6):
                next_offset = index
                if not results:
                    if remaining <= len("Source: ") + len(label):
                        raise Blocked("Memory source path exceeds response budget")
                    results.append(item[:remaining])
                    next_offset += 1
                break
            results.append(item)
        if next_offset is not None:
            if catalog:
                results.append(f"Next page: query=catalog:{next_offset}")
            else:
                prefix = f"Next page: query=search:{next_offset}:"
                results.append(prefix + (query if len(prefix) + len(query) <= 62 else "<same literal>"))
        elif catalog:
            results.append("End of catalog.")
        return "\n\n".join(results)[:limit]

    def related_sources(self, project, query):
        from .memory_relevance import terms
        import json
        try:
            base = self.note_path(Path("Projects") / ident(project))
            if not terms(query) or not base.is_dir():
                return ""
            names = self._ranked_notes.references(self, base, _note_candidates(base), query)
            return json.dumps(names, ensure_ascii=False) if names else ""
        except (Blocked, OSError, ValueError):
            return ""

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
