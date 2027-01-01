import pytest

from amazonia.memory import Vault
from amazonia.notes import apply, check, folder, index, normalize, read_all, reconcile
from amazonia.storage import Store, digest
from amazonia.tool_errors import ArgumentError, ToolError, looks_credential


def _vault(tmp_path):
    store = Store(tmp_path / "state")
    return Vault(tmp_path / "vault", store)


@pytest.fixture(autouse=True)
def _verified_local_storage_backend(tmp_path, request):
    if request.node.name == "test_unsupported_platform_and_filesystem_backends_fail_closed":
        return
    from amazonia.scoped_files import BackendUnavailable, ScopedDirectory

    try:
        scope = ScopedDirectory(tmp_path, ())
    except BackendUnavailable as exc:
        pytest.skip(str(exc))
    else:
        scope.close()


def test_save_update_forget_undo_and_revision(tmp_path):
    vault = _vault(tmp_path)
    saved = apply(vault, {"project": "", "text": "Use viridis for heatmaps",
                          "description": "Prefers the viridis palette",
                          "name": "figure-palette", "type": "preference",
                          "why": "The researcher asked for it"})
    note = vault.root / saved["path"]
    first = note.read_bytes()
    assert read_all(vault, "")[0]["revision"] == saved["revision"]
    updated = dict(normalize({"project": "", "text": "Use cividis for heatmaps",
                              "description": "Prefers the cividis palette",
                              "name": "figure-palette", "type": "preference",
                              "revision": saved["revision"]}))
    changed = apply(vault, updated)
    assert (vault.root / " _AMAZONIA".strip() / "Memory/archive/figure-palette.md").read_bytes() == first
    apply(vault, {"operation": "undo", "project": "", "name": "figure-palette",
                  "revision": changed["revision"]})
    assert note.read_bytes() == first


def test_forget_then_undo_and_index(tmp_path):
    vault = _vault(tmp_path)
    saved = apply(vault, {"text": "Keep this reference", "name": "keep-reference",
                          "description": "A reference"})
    found = read_all(vault, "")[0]
    forgotten = apply(vault, {"operation": "forget", "name": "keep-reference",
                              "revision": found["revision"], "project": ""})
    assert not (vault.root / saved["path"]).exists()
    restored = apply(vault, {"operation": "undo", "name": "keep-reference", "project": "",
                             "revision": forgotten["revision"]})
    assert (vault.root / restored["path"]).exists()
    assert "keep-reference (project)" in index(vault, "")


def test_check_is_read_only_duplicate_limit_and_secrets(tmp_path):
    vault = _vault(tmp_path)
    before = {p.relative_to(vault.root): p.read_bytes() for p in vault.root.rglob("*") if p.is_file()}
    request = {"text": "Use viridis", "name": "palette", "description": "Viridis palette"}
    check(vault, request)
    after = {p.relative_to(vault.root): p.read_bytes() for p in vault.root.rglob("*") if p.is_file()}
    assert after == before
    apply(vault, request)
    with pytest.raises(ToolError):
        check(vault, request)
    with pytest.raises(ToolError):
        check(vault, {"text": "AIzaEXAMPLE", "name": "credential", "description": "Credential"})
    assert not looks_credential("A DOI 10.1234/example and file /tmp/result.csv")
    assert looks_credential("hf_exampletoken")


def test_project_confinement_names_and_hand_edit(tmp_path):
    vault = _vault(tmp_path)
    for hostile in ("../escape", "a/b"):
        with pytest.raises((ArgumentError, ToolError)):
            apply(vault, {"project": hostile, "text": "text", "name": "sample",
                          "description": "Sample"})
    saved = apply(vault, {"text": "A hand-editable note", "name": "editable",
                          "description": "Editable"})
    note = vault.root / saved["path"]
    note.write_bytes(note.read_bytes().replace(b"A hand-editable note", b"A researcher edit"))
    old = saved["revision"]
    with pytest.raises(ToolError):
        check(vault, {"text": "A new value", "name": "editable", "description": "Editable",
                      "revision": old})


def test_read_only_preflight_leaves_absent_scope_absent_and_accepts_references(tmp_path):
    vault = _vault(tmp_path)
    request = {"name": "gene-ref", "description": "Gene result", "text": "TP53 observation",
               "evidence": "doi:10.1234/example"}
    check(vault, request)
    assert not (vault.root / "_AMAZONIA").exists()
    request["evidence"] = "path:/research/results/run-1.csv"
    assert check(vault, request)["evidence"] == request["evidence"]
    apply(vault, request)
    assert read_all(vault)[0]["evidence"] == "path:/research/results/run-1.csv"


def test_credential_shaped_name_and_project_are_refused_without_leaking(tmp_path):
    vault = _vault(tmp_path)
    for fields in ({"name": "sk-syntheticSentinel", "description": "Safe", "text": "Safe"},
                   {"project": "sk-syntheticSentinel", "name": "safe", "description": "Safe", "text": "Safe"}):
        with pytest.raises((ArgumentError, ToolError)) as caught:
            apply(vault, fields)
        assert "syntheticSentinel" not in str(caught.value)
        assert "syntheticSentinel" not in repr(getattr(caught.value, "details", {}))
    assert not (vault.root / "_AMAZONIA").exists()
    assert not (vault.root / "Projects").exists()


@pytest.mark.parametrize("backend_error", [False, True])
def test_crash_after_authoritative_save_keeps_old_note_recoverable(tmp_path, monkeypatch, backend_error):
    from amazonia.scoped_files import BackendUnavailable, ScopedDirectory
    vault = _vault(tmp_path)
    saved = apply(vault, {"name": "crash", "description": "Crash note",
                          "text": "First exact bytes"})
    note = vault.root / saved["path"]
    old = note.read_bytes()
    real_write = ScopedDirectory.write_atomic
    calls = 0
    def interrupted(scope, name, value):
        nonlocal calls
        if name.endswith(".md"):
            calls += 1
        result = real_write(scope, name, value)
        if calls == 2:
            failure = BackendUnavailable if backend_error else OSError
            raise failure("synthetic interruption")
        return result
    monkeypatch.setattr(ScopedDirectory, "write_atomic", interrupted)
    with pytest.raises(ToolError) as failed:
        apply(vault, {"name": "crash", "description": "Crash note",
                      "text": "Changed exact bytes", "revision": saved["revision"]})
    assert "availability" not in failed.value.details
    assert note.read_bytes() != old
    archive = note.parent / "archive" / note.name
    assert archive.read_bytes() == old
    assert (archive.parent / ".crash.pending").exists()
    monkeypatch.setattr(ScopedDirectory, "write_atomic", real_write)
    reconcile(vault, "", "crash")
    assert archive.read_bytes() == old
    assert not (archive.parent / ".crash.pending").exists()


def test_archive_commit_failure_preserves_both_versions_and_retry_works(tmp_path, monkeypatch):
    from amazonia.scoped_files import ScopedDirectory

    vault = _vault(tmp_path)
    saved = apply(vault, {"name": "recover", "description": "Recover", "text": "Before"})
    note = vault.root / saved["path"]
    prior = note.read_bytes()
    real_write = ScopedDirectory.write_atomic

    def fail_after_archive(scope, name, value):
        result = real_write(scope, name, value)
        if scope.parts[-1] == "archive" and name == "recover.md":
            raise OSError("synthetic interruption after archive commit")
        return result

    monkeypatch.setattr(ScopedDirectory, "write_atomic", fail_after_archive)
    request = {"name": "recover", "description": "Recover", "text": "After",
               "revision": saved["revision"]}
    with pytest.raises(ToolError):
        apply(vault, request)
    archive = note.parent / "archive" / note.name
    updated = note.read_bytes()
    assert updated != prior
    assert archive.read_bytes() == prior
    assert list(archive.parent.glob(".recover.pending"))
    monkeypatch.setattr(ScopedDirectory, "write_atomic", real_write)
    reconcile(vault, "", "recover")
    assert archive.read_bytes() == prior
    assert note.read_bytes() == updated
    assert not list(archive.parent.glob(".recover.pending"))


def test_third_save_failure_keeps_preexisting_archive_byte_exact(tmp_path, monkeypatch):
    from amazonia.scoped_files import ScopedDirectory

    vault = _vault(tmp_path)
    first = apply(vault, {"name": "three-saves", "description": "Versions", "text": "First"})
    second = apply(vault, {"name": "three-saves", "description": "Versions", "text": "Second",
                          "revision": first["revision"]})
    note = vault.root / second["path"]
    archive = note.parent / "archive" / note.name
    current_before = note.read_bytes()
    archive_before = archive.read_bytes()
    real_write = ScopedDirectory.write_atomic

    def fail_before_current(scope, name, value):
        if scope.parts[-1] == "Memory" and name == "three-saves.md":
            raise OSError("synthetic failure before current commit")
        return real_write(scope, name, value)

    monkeypatch.setattr(ScopedDirectory, "write_atomic", fail_before_current)
    with pytest.raises(ToolError):
        apply(vault, {"name": "three-saves", "description": "Versions", "text": "Third",
                      "revision": second["revision"]})
    assert note.read_bytes() == current_before
    assert archive.read_bytes() == archive_before
    monkeypatch.setattr(ScopedDirectory, "write_atomic", real_write)
    reconcile(vault, "", "three-saves")
    assert note.read_bytes() == current_before
    assert archive.read_bytes() == archive_before


def test_interrupted_forget_reconciles_from_pending_revision(tmp_path, monkeypatch):
    from amazonia.scoped_files import ScopedDirectory

    vault = _vault(tmp_path)
    saved = apply(vault, {"name": "forget-recovery", "description": "Forget", "text": "Keep"})
    note = vault.root / saved["path"]
    original = note.read_bytes()
    archive = note.parent / "archive" / note.name
    real_unlink = ScopedDirectory.unlink

    def fail_after_unlink(scope, name):
        result = real_unlink(scope, name)
        if scope.parts[-1] == "Memory" and name == "forget-recovery.md":
            raise OSError("synthetic failure after forget commit")
        return result

    monkeypatch.setattr(ScopedDirectory, "unlink", fail_after_unlink)
    with pytest.raises(ToolError):
        apply(vault, {"operation": "forget", "name": "forget-recovery", "revision": saved["revision"]})
    assert not note.exists()
    assert not archive.exists()
    assert (archive.parent / ".forget-recovery.pending").exists()
    monkeypatch.setattr(ScopedDirectory, "unlink", real_unlink)
    reconcile(vault, "", "forget-recovery")
    assert archive.read_bytes() == original
    assert not (archive.parent / ".forget-recovery.pending").exists()


def test_index_failure_after_commit_is_rebuilt_on_retry(tmp_path, monkeypatch):
    from amazonia.scoped_files import ScopedDirectory

    vault = _vault(tmp_path)
    saved = apply(vault, {"name": "index-retry", "description": "First", "text": "First value"})
    real_write = ScopedDirectory.write_atomic

    def fail_index_write(scope, name, value):
        if scope.parts[-1] == "Memory" and name == "MEMORY.md":
            raise OSError("synthetic interruption before index write")
        return real_write(scope, name, value)

    monkeypatch.setattr(ScopedDirectory, "write_atomic", fail_index_write)
    request = {"name": "index-retry", "description": "Updated", "text": "Updated value",
               "revision": saved["revision"]}
    with pytest.raises(ToolError):
        apply(vault, request)
    monkeypatch.setattr(ScopedDirectory, "write_atomic", real_write)
    with pytest.raises(ToolError):
        apply(vault, request)
    disk_index = (vault.root / "_AMAZONIA" / "Memory" / "MEMORY.md").read_text(encoding="utf-8")
    assert "First" in disk_index
    reconcile(vault, "", "index-retry")
    disk_index = (vault.root / "_AMAZONIA" / "Memory" / "MEMORY.md").read_text(encoding="utf-8")
    assert "Updated" in disk_index
    assert "First" not in disk_index
    assert "index-retry" in index(vault)


def test_marker_cleanup_failure_keeps_committed_state_reconcilable(tmp_path, monkeypatch):
    from amazonia.scoped_files import ScopedDirectory

    vault = _vault(tmp_path)
    saved = apply(vault, {"name": "cleanup-retry", "description": "Before", "text": "First"})
    real_unlink = ScopedDirectory.unlink

    def fail_pending_cleanup(scope, name):
        if scope.parts[-1] == "archive" and name == ".cleanup-retry.pending":
            raise OSError("synthetic interruption before marker cleanup")
        return real_unlink(scope, name)

    monkeypatch.setattr(ScopedDirectory, "unlink", fail_pending_cleanup)
    with pytest.raises(ToolError):
        apply(vault, {"name": "cleanup-retry", "description": "After", "text": "Second",
                      "revision": saved["revision"]})
    monkeypatch.setattr(ScopedDirectory, "unlink", real_unlink)
    note = vault.root / "_AMAZONIA" / "Memory" / "cleanup-retry.md"
    archive = note.parent / "archive" / note.name
    marker = archive.parent / ".cleanup-retry.pending"
    live_before, archive_before = note.read_bytes(), archive.read_bytes()
    reconcile(vault, "", "cleanup-retry")
    assert note.read_bytes() == live_before
    assert archive.read_bytes() == archive_before
    assert not marker.exists()
    assert "cleanup-retry" in index(vault)


def test_interrupted_undo_recovers_current_and_archived_versions(tmp_path, monkeypatch):
    from amazonia.scoped_files import ScopedDirectory

    vault = _vault(tmp_path)
    saved = apply(vault, {"name": "undo-recovery", "description": "Undo", "text": "Original"})
    note = vault.root / saved["path"]
    original = note.read_bytes()
    changed = apply(vault, {"name": "undo-recovery", "description": "Undo", "text": "Changed",
                            "revision": saved["revision"]})
    current = note.read_bytes()
    real_write = ScopedDirectory.write_atomic

    def fail_after_note(scope, name, value):
        result = real_write(scope, name, value)
        if scope.parts[-1] == "Memory" and name == "undo-recovery.md":
            raise OSError("synthetic interruption during undo")
        return result

    monkeypatch.setattr(ScopedDirectory, "write_atomic", fail_after_note)
    request = {"operation": "undo", "name": "undo-recovery", "revision": changed["revision"]}
    with pytest.raises(ToolError):
        apply(vault, request)
    monkeypatch.setattr(ScopedDirectory, "write_atomic", real_write)
    with pytest.raises(ToolError):
        apply(vault, request)
    reconcile(vault, "", "undo-recovery")
    archive = note.parent / "archive" / note.name
    assert note.read_bytes() == original
    assert archive.read_bytes() == current
    assert not list(archive.parent.glob(".*undo-recovery*"))


def test_invalid_archive_refuses_update_without_overwriting_current(tmp_path):
    vault = _vault(tmp_path)
    saved = apply(vault, {"name": "bad-archive", "description": "Archive", "text": "Current"})
    note = vault.root / saved["path"]
    archive = note.parent / "archive" / note.name
    archive.write_bytes(b"corrupt archive")
    current = note.read_bytes()
    with pytest.raises(ToolError):
        apply(vault, {"name": "bad-archive", "description": "Archive", "text": "Replacement",
                      "revision": saved["revision"]})
    assert note.read_bytes() == current
    assert archive.read_bytes() == b"corrupt archive"


def test_restore_at_capacity_is_refused(tmp_path):
    vault = _vault(tmp_path)
    first = apply(vault, {"name": "removed", "description": "Removed", "text": "Restore me"})
    forgotten = apply(vault, {"operation": "forget", "name": "removed", "revision": first["revision"]})
    for number in range(64):
        apply(vault, {"name": f"full-{number}", "description": f"Full {number}", "text": f"Value {number}"})
    with pytest.raises(ToolError):
        apply(vault, {"operation": "undo", "name": "removed", "revision": forgotten["revision"]})
    assert len(read_all(vault)) == 64


def test_verified_evidence_keeps_project_receipt_and_recovery_limits(tmp_path):
    import ast
    import inspect

    from amazonia.project_memory import verified_evidence

    store = Store(tmp_path / "state")
    event = {"source": "receipt-1", "kind": "method", "scope": "cedar",
             "outcome": "verified", "independently_verified": True, "evidence": "check-1"}
    record = {"recent": [event], "lessons": [{"kind": "method", "scope": "cedar",
                                               "evidence": ["receipt-1"]}]}
    store.put("project_memory", "cedar", record)
    fields = {key: event[key] for key in ("source", "kind", "scope", "outcome",
                                         "independently_verified", "evidence")}
    store.put("project_memory_receipts", "e-" + digest(["cedar", event["source"]])[:40],
              {"digest": digest(fields)})
    rows = verified_evidence(store, "cedar")
    assert rows[0]["id"] == "receipt-1"
    assert rows[1]["limitation"] == "Recovery does not establish root cause"
    assert verified_evidence(store, "maple") == []
    parsed = ast.parse(inspect.getsource(verified_evidence))
    assert not any(isinstance(node, ast.ImportFrom) and node.module and "learning" in node.module
                   for node in ast.walk(parsed))
    store.put("project_memory_receipts", "e-" + digest(["cedar", event["source"]])[:40],
              {"digest": "mismatch"})
    assert all(row["id"] != "receipt-1" for row in verified_evidence(store, "cedar"))


def test_codec_round_trips_delimiters_quotes_backslashes_and_lines(tmp_path):
    vault = _vault(tmp_path)
    body = 'Keep "quoted": C:\\data\\run\nSecond line\n\nWhy: this belongs in the body'
    saved = apply(vault, {"name": "round-trip", "description": 'A "quoted" \\ path',
                          "text": body, "why": "A separate rationale: no quote"})
    row = read_all(vault)[0]
    assert row["text"] == body
    assert row["why"] == "A separate rationale: no quote"
    assert row["revision"] == saved["revision"]


def test_one_line_fields_reject_unicode_line_boundaries_and_keep_rationale_space(tmp_path):
    vault = _vault(tmp_path)
    for field in ("description", "why"):
        request = {"name": "line-boundary", "description": "Safe", "text": "Useful",
                   "why": "Reason"}
        request[field] = "before\u2028after"
        with pytest.raises(ArgumentError):
            apply(vault, request)
    assert not list(vault.root.rglob("*.md"))
    saved = apply(vault, {"name": "rationale-space", "description": "Rationale",
                          "text": "Useful", "why": "  keep surrounding space  "})
    assert read_all(vault)[0]["why"] == "  keep surrounding space  "
    assert len(index(vault)) <= 2400
    disk = (vault.root / saved["path"]).parent / "MEMORY.md"
    assert disk.read_text(encoding="utf-8") == index(vault)
    assert len(disk.read_text(encoding="utf-8")) <= 2400


def test_unreadable_note_cannot_be_overwritten_and_list_reports_names(tmp_path):
    vault = _vault(tmp_path)
    base = vault.root / "_AMAZONIA" / "Memory"
    base.mkdir(parents=True)
    note = base / "broken.md"
    note.write_bytes(b"not a note; preserve these bytes")
    result = read_all(vault)
    assert result == []
    assert result.unreadable == ["broken.md"]
    with pytest.raises(ToolError):
        apply(vault, {"name": "broken", "description": "Replacement", "text": "new bytes"})
    assert note.read_bytes() == b"not a note; preserve these bytes"


def test_unreadable_list_is_bounded_and_refuses_writes_when_incomplete(tmp_path):
    vault = _vault(tmp_path)
    base = vault.root / "_AMAZONIA" / "Memory"
    base.mkdir(parents=True)
    for number in range(20):
        (base / f"broken-{number:02d}.md").write_bytes(b"not a note")
    result = read_all(vault)
    assert len(result.unreadable) == 16
    assert result.unreadable_omitted == 4
    with pytest.raises(ToolError):
        apply(vault, {"name": "new-note", "description": "New", "text": "Value"})


def test_directory_scan_bound_fails_closed(tmp_path):
    vault = _vault(tmp_path)
    base = vault.root / "_AMAZONIA" / "Memory"
    base.mkdir(parents=True)
    for number in range(257):
        (base / f"entry-{number:03d}.txt").touch()
    with pytest.raises(ToolError):
        read_all(vault)


def test_whitespace_text_and_unstructured_evidence_are_rejected_without_writes(tmp_path):
    vault = _vault(tmp_path)
    before = {p.relative_to(vault.root): p.read_bytes() for p in vault.root.rglob("*") if p.is_file()}
    for fields in ({"text": " \n\t ", "name": "blank", "description": "Blank"},
                   {"text": "Useful", "name": "quote", "description": "Useful", "evidence": "A quoted sentence"}):
        with pytest.raises(ArgumentError):
            check(vault, fields)
    after = {p.relative_to(vault.root): p.read_bytes() for p in vault.root.rglob("*") if p.is_file()}
    assert after == before


def test_same_revision_writers_have_one_winner(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    import amazonia.notes as notes

    vault = _vault(tmp_path)
    saved = apply(vault, {"name": "race", "description": "Race", "text": "Initial"})
    stale_checked = Event()
    first_committed = Event()
    real_check = notes.check
    def gated_check(v, request, **kwargs):
        result = real_check(v, request, **kwargs)
        if request.get("text") == "Stale update" and kwargs.get("base") is None:
            stale_checked.set()
            assert first_committed.wait(5)
        return result

    monkeypatch.setattr(notes, "check", gated_check)
    def stale_writer():
        try:
            return apply(vault, {"name": "race", "description": "Race", "text": "Stale update",
                                 "revision": saved["revision"]})
        except ToolError:
            return None
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(stale_writer)
        assert stale_checked.wait(5)
        first = apply(vault, {"name": "race", "description": "Race", "text": "First update",
                              "revision": saved["revision"]})
        first_committed.set()
        assert future.result(timeout=5) is None
    assert first["revision"] != saved["revision"]
    assert len(read_all(vault)) == 1


def test_parent_identity_replacement_is_refused_before_handle_write(tmp_path):
    import os

    from amazonia.scoped_files import ScopedDirectory
    from amazonia.storage import Blocked

    vault = _vault(tmp_path)
    base_path = vault.root / "_AMAZONIA" / "Memory"
    base_path.mkdir(parents=True)
    outside = tmp_path / "neighbor"
    outside.mkdir()
    sentinel = outside / "sentinel.md"
    sentinel.write_bytes(b"untouched")
    scope = ScopedDirectory(vault.root, folder("").parts)
    parent = scope._fds[-2]
    os.rename("Memory", "MovedMemory", src_dir_fd=parent, dst_dir_fd=parent)
    os.mkdir("Memory", mode=0o700, dir_fd=parent)
    try:
        with pytest.raises(Blocked):
            scope.write_atomic("intruder.md", b"should not be redirected")
        assert not (base_path / "intruder.md").exists()
        assert (vault.root / "_AMAZONIA" / "MovedMemory" / "intruder.md").exists() is False
        assert sentinel.read_bytes() == b"untouched"
    finally:
        scope.close()


def test_unsupported_platform_and_filesystem_backends_fail_closed(tmp_path, monkeypatch):
    import amazonia.scoped_files as scoped_files

    vault = _vault(tmp_path)
    base = folder("").parts
    before = {p.relative_to(vault.root) for p in vault.root.rglob("*")}
    monkeypatch.setattr(scoped_files.sys, "platform", "win32")
    with pytest.raises(scoped_files.Blocked):
        scoped_files.ScopedDirectory(vault.root, base, create=True)
    with pytest.raises(ToolError) as unavailable:
        check(vault, {"name": "unavailable", "description": "Unavailable", "text": "Value"})
    assert unavailable.value.details.get("availability") == "unavailable"
    monkeypatch.setattr(scoped_files.sys, "platform", "linux")
    monkeypatch.setattr(scoped_files, "_filesystem_type", lambda _fd: "nfs")
    with pytest.raises(scoped_files.Blocked):
        scoped_files.ScopedDirectory(vault.root, base, create=True)
    assert {p.relative_to(vault.root) for p in vault.root.rglob("*")} == before


def test_casefold_alias_and_hardlink_entries_are_unreadable(tmp_path):
    import os

    from amazonia.scoped_files import ScopedDirectory
    from amazonia.storage import Blocked

    vault = _vault(tmp_path)
    saved = apply(vault, {"name": "alias", "description": "Alias", "text": "Visible"})
    note = vault.root / saved["path"]
    alias = note.with_name("ALIAS.md")
    alias.write_bytes(note.read_bytes())
    scope = ScopedDirectory(vault.root, folder("").parts)
    with pytest.raises(Blocked):
        scope.list_regular()
    scope.close()
    alias.unlink()
    outside = tmp_path / "outside-hardlink.md"
    os.link(note, outside)
    assert read_all(vault).unreadable == ["alias.md"]


def test_scoped_backend_has_no_path_based_note_io():
    import ast
    import inspect

    from amazonia import notes, scoped_files

    tree = ast.parse(inspect.getsource(scoped_files))
    root_opens = 0
    for call in (node for node in ast.walk(tree) if isinstance(node, ast.Call)):
        func = call.func
        if not isinstance(func, ast.Attribute) or not isinstance(func.value, ast.Name) or func.value.id != "os":
            continue
        if func.attr in {"mkdir", "stat", "unlink"}:
            assert any(item.arg == "dir_fd" for item in call.keywords), func.attr
        elif func.attr == "open":
            root = bool(call.args and isinstance(call.args[0], ast.Attribute)
                        and call.args[0].attr == "root")
            if root:
                root_opens += 1
            elif (call.args and isinstance(call.args[0], ast.JoinedStr)
                  and any(isinstance(part, ast.Constant) and part.value == "/proc/self/fd/"
                          for part in call.args[0].values)):
                assert not any(item.arg == "dir_fd" for item in call.keywords)
            else:
                assert any(item.arg == "dir_fd" for item in call.keywords)
        elif func.attr == "replace":
            assert {item.arg for item in call.keywords} >= {"src_dir_fd", "dst_dir_fd"}
        elif func.attr == "scandir":
            assert len(call.args) == 1
            assert isinstance(call.args[0], ast.Name) or isinstance(call.args[0], ast.Attribute)
            assert not isinstance(call.args[0], ast.Constant)
        elif func.attr == "listdir":
            assert call.args and (isinstance(call.args[0], ast.Name)
                                  or isinstance(call.args[0], ast.Attribute))
    assert root_opens == 1
    note_tree = ast.parse(inspect.getsource(notes))
    forbidden = {"open", "read_text", "read_bytes", "write_text", "write_bytes", "mkdir",
                 "exists", "is_file", "is_dir"}
    assert not any(isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                   and node.func.attr in forbidden for node in ast.walk(note_tree))


def test_invalid_undo_name_refuses_before_recovery_or_filesystem_access(tmp_path, monkeypatch):
    import amazonia.notes as notes
    from amazonia.scoped_files import ScopedDirectory

    vault = _vault(tmp_path)
    neighbor = tmp_path / "neighbor"
    neighbor.mkdir()
    (neighbor / "canary").write_bytes(b"outside")
    saved = apply(vault, {"name": "safe-note", "description": "Safe", "text": "Keep"})
    before = {path.relative_to(vault.root): path.read_bytes()
              for path in vault.root.rglob("*") if path.is_file()}
    real_open = __import__("os").open
    def reject_all_opens(*args, **kwargs):
        raise AssertionError("invalid component reached filesystem")
    monkeypatch.setattr(__import__("os"), "open", reject_all_opens)
    monkeypatch.setattr(notes, "_recover_pending", lambda *args: (_ for _ in ()).throw(
        AssertionError("invalid component reached recovery")))
    with pytest.raises(ArgumentError):
        apply(vault, {"operation": "undo", "name": "../safe-note", "revision": saved["revision"]})
    monkeypatch.setattr(__import__("os"), "open", real_open)
    with pytest.raises(ToolError):
        apply(vault, {"name": "safe-note", "description": "Stale", "text": "Stale",
                      "revision": "0000000000000000"})
    after = {path.relative_to(vault.root): path.read_bytes()
             for path in vault.root.rglob("*") if path.is_file()}
    assert after == before
    assert (neighbor / "canary").read_bytes() == b"outside"


def test_descriptor_components_are_validated_before_io(tmp_path, monkeypatch):
    import os
    from amazonia.scoped_files import ScopedDirectory
    from amazonia.storage import Blocked

    vault = _vault(tmp_path)
    calls = []
    scope = ScopedDirectory(vault.root, folder("").parts, create=True)
    real_open = os.open
    def tracked(*args, **kwargs):
        calls.append((args, kwargs))
        return real_open(*args, **kwargs)
    monkeypatch.setattr(os, "open", tracked)
    with pytest.raises(Blocked):
        ScopedDirectory(vault.root, ("..", "Memory"))
    assert calls == []
    calls.clear()
    with pytest.raises(Blocked):
        scope.read("../outside")
    with pytest.raises(Blocked):
        scope.write_atomic("/absolute", b"x")
    with pytest.raises(Blocked):
        scope.child("bad/name")
    assert calls == []
    scope.close()


def test_directory_move_after_identity_check_keeps_write_on_pinned_object(tmp_path, monkeypatch):
    import os
    from amazonia.scoped_files import ScopedDirectory
    from amazonia.storage import Blocked

    vault = _vault(tmp_path)
    memory = vault.root / "_AMAZONIA" / "Memory"
    memory.mkdir(parents=True)
    neighbor = tmp_path / "neighbor"
    neighbor.mkdir()
    (neighbor / "canary").write_bytes(b"outside")
    scope = ScopedDirectory(vault.root, folder("").parts)
    real_verify = scope.verify
    moved = False
    def move_after_check():
        nonlocal moved
        real_verify()
        if not moved:
            parent = scope._fds[-2]
            os.rename("Memory", "MovedMemory", src_dir_fd=parent, dst_dir_fd=parent)
            os.mkdir("Memory", mode=0o700, dir_fd=parent)
            moved = True
    monkeypatch.setattr(scope, "verify", move_after_check)
    with pytest.raises(Blocked):
        scope.write_atomic("pinned.md", b"attached to original object")
    assert (vault.root / "_AMAZONIA" / "MovedMemory" / "pinned.md").read_bytes() == b"attached to original object"
    assert not (memory / "pinned.md").exists()
    assert (neighbor / "canary").read_bytes() == b"outside"
    scope.close()


def test_mount_crossing_is_rejected_after_open(tmp_path, monkeypatch):
    import amazonia.scoped_files as scoped
    from amazonia.storage import Blocked

    vault = _vault(tmp_path)
    path = vault.root / "_AMAZONIA" / "Memory"
    path.mkdir(parents=True)
    identifiers = iter((1, 2, 1))
    monkeypatch.setattr(scoped, "_mount_id", lambda _fd: next(identifiers))
    with pytest.raises(Blocked, match="mount boundary"):
        scoped.ScopedDirectory(vault.root, folder("").parts)


def test_archive_mount_crossing_is_rejected(tmp_path, monkeypatch):
    import amazonia.scoped_files as scoped
    from amazonia.storage import Blocked

    vault = _vault(tmp_path)
    path = vault.root / "_AMAZONIA" / "Memory"
    (path / "archive").mkdir(parents=True)
    identifiers = iter((1, 1, 1, 1, 1, 2, 1))
    monkeypatch.setattr(scoped, "_mount_id", lambda _fd: next(identifiers))
    base = scoped.ScopedDirectory(vault.root, folder("").parts)
    with pytest.raises(Blocked, match="mount boundary"):
        base.child("archive")
    base.close()


def test_vault_store_and_neighbor_snapshots_cover_mutations(tmp_path):
    def snapshot(root):
        rows = {}
        if not root.exists():
            return rows
        for path in root.rglob("*"):
            relative = path.relative_to(root).as_posix()
            if path.is_symlink():
                rows[relative] = ("link", path.readlink().as_posix())
            elif path.is_dir():
                rows[relative] = ("directory",)
            else:
                rows[relative] = ("file", path.read_bytes())
        return rows

    vault = _vault(tmp_path)
    neighbor = tmp_path / "neighbor-scope"
    neighbor.mkdir()
    canary = neighbor / "canary.md"
    canary.write_bytes(b"outside the selected scope")
    with vault.store.transaction("memory"):
        pass
    vault_before = snapshot(vault.root)
    store_before = snapshot(vault.store.root)
    neighbor_before = snapshot(neighbor)
    check(vault, {"name": "scoped", "description": "Scope", "text": "First"})
    assert index(vault) == "<!-- Generated from the notes in this folder. Edit a note, not this file. -->\n"
    assert snapshot(vault.root) == vault_before
    assert snapshot(vault.store.root) == store_before
    saved = apply(vault, {"name": "scoped", "description": "Scope", "text": "First"})
    changed = apply(vault, {"name": "scoped", "description": "Scope", "text": "Second",
                            "revision": saved["revision"]})
    forgotten = apply(vault, {"operation": "forget", "name": "scoped", "revision": changed["revision"]})
    apply(vault, {"operation": "undo", "name": "scoped", "revision": forgotten["revision"]})
    vault_after = snapshot(vault.root)
    changed_paths = {name for name in set(vault_before) | set(vault_after)
                     if vault_before.get(name) != vault_after.get(name)}
    assert all(name in {"_AMAZONIA", "_AMAZONIA/Memory"} or name.startswith("_AMAZONIA/Memory/")
               for name in changed_paths)
    assert snapshot(vault.store.root) == store_before
    assert snapshot(neighbor) == neighbor_before


def test_generated_index_is_live_bounded_and_preserves_owned_file(tmp_path):
    vault = _vault(tmp_path)
    first = apply(vault, {"name": "old-entry", "description": "Old entry", "text": "Old"})
    second = apply(vault, {"name": "new-entry", "description": "New entry", "text": "New"})
    generated = index(vault)
    assert generated.index("new-entry") < generated.index("old-entry")
    assert len(generated) <= 2400

    memory = vault.root / "_AMAZONIA" / "Memory" / "MEMORY.md"
    memory.write_bytes(b"Researcher-owned index\nKeep byte exact\n")
    owned = memory.read_bytes()
    apply(vault, {"name": "another", "description": "Another", "text": "Third"})
    assert memory.read_bytes() == owned
    assert "another" in index(vault)
    assert first["revision"] and second["revision"]


def test_index_omission_suffix_counts_exact_unincluded_entries(tmp_path):
    from amazonia.note_format import index_text

    rows = [{"name": f"long-{number:02d}", "type": "reference", "description": "d" * 140,
             "updated": f"2026-01-{(number % 28) + 1:02d}"} for number in range(64)]
    rendered = index_text(rows)
    assert len(rendered) <= 2400
    omitted = int(rendered.rsplit("... ", 1)[1].split(" ", 1)[0])
    included = sum(line.startswith("- ") for line in rendered.splitlines())
    assert omitted + included == len(rows)


@pytest.mark.parametrize("field,value", [
    ("description", "hf_syntheticSentinel"), ("text", "AIzaSyntheticSentinel"),
    ("why", "Bearer syntheticSentinel"), ("evidence", "token=syntheticSentinel"),
    ("source", "hf_syntheticSentinel"), ("name", "sk-syntheticSentinel"),
])
def test_credentials_are_refused_in_persisted_fields(field, value, tmp_path):
    vault = _vault(tmp_path)
    request = {"name": "credential-check", "description": "Ordinary description", "text": "Ordinary text"}
    request[field] = value
    with pytest.raises(ToolError) as caught:
        apply(vault, request)
    assert "syntheticSentinel" not in str(caught.value)
    assert "syntheticSentinel" not in repr(caught.value.details)
    assert not list(vault.root.rglob("*.md"))


def test_symlink_and_malformed_controls(tmp_path):
    vault = _vault(tmp_path)
    base = vault.root / "_AMAZONIA" / "Memory"
    base.mkdir(parents=True)
    outside = tmp_path / "outside.md"
    outside.write_text("outside", encoding="utf-8")
    (base / "linked.md").symlink_to(outside)
    rows = read_all(vault, "")
    assert "linked.md" in rows.unreadable
    (base / "bad.md").write_text("not front matter", encoding="utf-8")
    rows = read_all(vault, "")
    assert "bad.md" in rows.unreadable
    with pytest.raises((ArgumentError, ToolError)):
        apply(vault, {"project": "CON", "name": "device", "description": "Device",
                      "text": "must not write"})


def test_sixty_four_note_limit_and_index_bound(tmp_path):
    vault = _vault(tmp_path)
    for number in range(64):
        apply(vault, {"name": f"note-{number}", "description": f"Note {number}",
                      "text": f"Synthetic memory {number}"})
    with pytest.raises(ToolError):
        apply(vault, {"name": "extra", "description": "Extra",
                      "text": "Synthetic extra"})
    rendered = index(vault)
    disk = (vault.root / "_AMAZONIA" / "Memory" / "MEMORY.md").read_text(encoding="utf-8")
    assert rendered == disk
    assert len(rendered) <= 2400


def test_stale_revision_cannot_recreate_note_after_forget_without_writes(tmp_path):
    vault = _vault(tmp_path)
    saved = apply(vault, {"name": "forgotten", "description": "Remembered", "text": "Value"})
    forgotten = apply(vault, {"operation": "forget", "name": "forgotten",
                              "revision": saved["revision"]})
    before = {path.relative_to(vault.root): path.read_bytes()
              for path in vault.root.rglob("*") if path.is_file()}
    with pytest.raises(ToolError):
        apply(vault, {"name": "forgotten", "description": "Recreate", "text": "Value",
                      "revision": saved["revision"]})
    after = {path.relative_to(vault.root): path.read_bytes()
             for path in vault.root.rglob("*") if path.is_file()}
    assert after == before
    assert forgotten["revision"]


def test_archive_less_hand_edited_scope_refuses_stale_save_without_creating_archive(tmp_path):
    from amazonia.note_format import render

    vault = _vault(tmp_path)
    memory = vault.root / "_AMAZONIA" / "Memory"
    memory.mkdir(parents=True)
    request = {"name": "hand-edited", "type": "project", "description": "Hand edited",
               "source": "researcher", "evidence": "", "why": "", "text": "Existing text"}
    (memory / "hand-edited.md").write_bytes(render(request))
    before_vault = {path.relative_to(vault.root): path.read_bytes()
                    for path in vault.root.rglob("*") if path.is_file()}
    before_store = {path.relative_to(vault.store.root): path.read_bytes()
                    for path in vault.store.root.rglob("*") if path.is_file()}
    with pytest.raises(ToolError):
        apply(vault, {"name": "hand-edited", "type": "project", "description": "Changed",
                      "text": "Replacement", "revision": "0000000000000000"})
    assert {path.relative_to(vault.root): path.read_bytes()
            for path in vault.root.rglob("*") if path.is_file()} == before_vault
    assert {path.relative_to(vault.store.root): path.read_bytes()
            for path in vault.store.root.rglob("*") if path.is_file()} == before_store
    assert not (memory / "archive").exists()


def test_pending_interrupted_forget_refusal_preserves_vault_and_store(tmp_path, monkeypatch):
    from amazonia.scoped_files import ScopedDirectory

    vault = _vault(tmp_path)
    saved = apply(vault, {"name": "pending-forget", "description": "Keep", "text": "Value"})
    note = vault.root / "_AMAZONIA" / "Memory" / "pending-forget.md"
    archive_dir = note.parent / "archive"
    real_unlink = ScopedDirectory.unlink

    def interrupt(scope, name):
        result = real_unlink(scope, name)
        if scope.parts[-1] == "Memory" and name == "pending-forget.md":
            raise OSError("after authoritative forget")
        return result

    monkeypatch.setattr(ScopedDirectory, "unlink", interrupt)
    with pytest.raises(ToolError):
        apply(vault, {"operation": "forget", "name": "pending-forget", "revision": saved["revision"]})
    monkeypatch.setattr(ScopedDirectory, "unlink", real_unlink)
    assert (archive_dir / ".pending-forget.pending").exists()
    before_vault = {path.relative_to(vault.root): path.read_bytes()
                    for path in vault.root.rglob("*") if path.is_file()}
    before_store = {path.relative_to(vault.store.root): path.read_bytes()
                    for path in vault.store.root.rglob("*") if path.is_file()}
    with pytest.raises(ToolError):
        apply(vault, {"operation": "undo", "name": "pending-forget", "revision": saved["revision"]})
    assert {path.relative_to(vault.root): path.read_bytes()
            for path in vault.root.rglob("*") if path.is_file()} == before_vault
    assert {path.relative_to(vault.store.root): path.read_bytes()
            for path in vault.store.root.rglob("*") if path.is_file()} == before_store


def test_reconcile_preserves_independent_archive_edit_after_committed_save(tmp_path, monkeypatch):
    from amazonia.scoped_files import ScopedDirectory

    vault = _vault(tmp_path)
    saved = apply(vault, {"name": "archive-diverged", "description": "Before", "text": "First"})
    note = vault.root / saved["path"]
    real_write = ScopedDirectory.write_atomic

    def interrupt_after_current(scope, name, value):
        result = real_write(scope, name, value)
        if scope.parts[-1] == "Memory" and name == "archive-diverged.md":
            raise OSError("after authoritative write")
        return result

    monkeypatch.setattr(ScopedDirectory, "write_atomic", interrupt_after_current)
    with pytest.raises(ToolError):
        apply(vault, {"name": "archive-diverged", "description": "After", "text": "Second",
                      "revision": saved["revision"]})
    monkeypatch.setattr(ScopedDirectory, "write_atomic", real_write)
    archive = note.parent / "archive" / note.name
    independent = b"operator edit, unrelated to the pending before-state"
    archive.write_bytes(independent)
    live_before = note.read_bytes()
    marker = archive.parent / ".archive-diverged.pending"
    marker_before = marker.read_bytes()
    with pytest.raises(ToolError):
        reconcile(vault, "", "archive-diverged")
    assert note.read_bytes() == live_before
    assert archive.read_bytes() == independent
    assert marker.read_bytes() == marker_before


def test_regular_leaf_with_different_mount_identity_is_refused(tmp_path, monkeypatch):
    import os
    import amazonia.scoped_files as scoped
    from amazonia.storage import Blocked

    vault = _vault(tmp_path)
    saved = apply(vault, {"name": "mount-leaf", "description": "Mount", "text": "Value"})
    note = vault.root / saved["path"]
    note_stat = note.stat()
    real_mount_id = scoped._mount_id

    def changed_leaf(fd):
        info = os.fstat(fd)
        if info.st_dev == note_stat.st_dev and info.st_ino == note_stat.st_ino:
            return real_mount_id(fd) + 1
        return real_mount_id(fd)

    monkeypatch.setattr(scoped, "_mount_id", changed_leaf)
    with pytest.raises(Blocked, match="mount boundary"):
        scoped.ScopedDirectory(vault.root, folder("").parts).read("mount-leaf.md")


@pytest.mark.parametrize(
    "count,width,extra,candidate_included,candidate_omitted,candidate_length,"
    "expected_length,expected_included,expected_omitted", [
    (18, 104, 0, 18, 0, 2400, 2400, 18, 0),
    (64, 84, 0, 21, 43, 2400, 2400, 21, 43),
    (23, 76, 0, 23, 0, 2401, 2332, 22, 1),
    (30, 54, 0, 29, 1, 2401, 2322, 28, 2),
])
def test_index_exact_boundary_fixtures_match_disk_and_keep_whole_entries(
        tmp_path, count, width, extra, candidate_included, candidate_omitted, candidate_length,
        expected_length, expected_included, expected_omitted):
    from amazonia.notes import _rebuild
    from amazonia.note_format import MARKER, render
    from amazonia.scoped_files import ScopedDirectory

    vault = _vault(tmp_path)
    scope = ScopedDirectory(vault.root, folder("").parts, create=True)
    try:
        for number in range(count):
            length = width + (extra if number == 0 else 0)
            description = "d " * (length // 2) + ("d" if length % 2 else "")
            request = {"name": f"entry-{number:02d}", "type": "reference",
                       "description": description, "source": "researcher", "evidence": "",
                       "why": "", "text": f"Distinct note body {number}"}
            scope.write_atomic(request["name"] + ".md", render(request))
        candidate_lines = [MARKER, *[
            f"- entry-{number:02d} (reference): " +
            "d " * ((width + (extra if number == 0 else 0)) // 2) +
            ("d" if (width + (extra if number == 0 else 0)) % 2 else "")
            for number in range(candidate_included)]]
        if candidate_omitted:
            candidate_lines.append(f"... {candidate_omitted} more: read_context memory")
        assert len("\n".join(candidate_lines) + "\n") == candidate_length
        _rebuild(vault, "", scope)
    finally:
        scope.close()
    rendered = index(vault)
    disk = (vault.root / "_AMAZONIA" / "Memory" / "MEMORY.md").read_text(encoding="utf-8")
    assert rendered == disk
    assert len(rendered) == expected_length
    assert sum(line.startswith("- ") for line in rendered.splitlines()) == expected_included
    suffixes = [line for line in rendered.splitlines() if line.startswith("...")]
    assert (int(suffixes[0].split()[1]) if suffixes else 0) == expected_omitted
    assert all(line.startswith(("- ", "...", "<!--")) for line in rendered.splitlines())


def test_invalid_or_unclassified_backend_never_enables_legacy_fallback(tmp_path, monkeypatch):
    from amazonia import scoped_files
    from amazonia.storage import Blocked

    vault = _vault(tmp_path)
    request = {"name": "fallback", "description": "Manual note", "text": "Value"}
    monkeypatch.setattr(scoped_files, "_filesystem_type", lambda _fd: "nfs")
    with pytest.raises(ToolError) as unavailable:
        apply(vault, request)
    assert unavailable.value.details["availability"] == "unavailable"
    with pytest.raises(ArgumentError) as missing:
        apply(vault, {"name": "fallback", "description": "Manual note"})
    assert missing.value.details["field"] == "text"
    with pytest.raises(ArgumentError):
        apply(vault, dict(request, text="\ud800"))

    monkeypatch.setattr(scoped_files, "_filesystem_type", lambda _fd: "")
    with pytest.raises(ToolError) as unclassified:
        apply(vault, request)
    assert "availability" not in unclassified.value.details
    monkeypatch.setattr(scoped_files, "_filesystem_type", lambda _fd: "ext4")

    def fail_inspection(_fd):
        raise Blocked("Mount inspection failed")

    monkeypatch.setattr(scoped_files, "_mount_id", fail_inspection)
    with pytest.raises(ToolError) as protected:
        apply(vault, request)
    assert "availability" not in protected.value.details
    assert list(vault.root.iterdir()) == []


def test_hand_edited_note_can_be_updated_without_a_preexisting_archive(tmp_path):
    from amazonia.note_format import render

    vault = _vault(tmp_path)
    memory = vault.root / folder("")
    memory.mkdir(parents=True)
    prior = normalize({"name": "original", "text": "Prior note"})
    original = render(prior)
    (memory / "original.md").write_bytes(original)
    revision = read_all(vault)[0]["revision"]
    apply(vault, {"name": "original", "text": "New note", "revision": revision})
    assert (memory / "archive" / "original.md").read_bytes() == original
    assert read_all(vault)[0]["text"] == "New note"


def test_note_io_arguments_are_scoped_including_temp_cleanup(tmp_path, monkeypatch):
    import os
    import sys
    from functools import wraps
    from pathlib import Path

    vault = _vault(tmp_path)
    events = []
    real_replace = os.replace
    fail_replace = False

    def observe(operation):
        original = getattr(os, operation)

        @wraps(original)
        def watched(path, *args, **kwargs):
            caller = sys._getframe(1).f_globals["__name__"]
            if caller == "amazonia.scoped_files":
                events.append((operation, path))
                if operation == "scandir":
                    assert isinstance(path, int)
                elif operation == "open" and path == vault.root:
                    assert isinstance(path, Path)
                elif operation == "open" and isinstance(path, str) and path.startswith("/proc/self/fd/"):
                    assert path.rsplit("/", 1)[1].isdigit()
                else:
                    assert isinstance(path, str) and Path(path).name == path
                    if operation == "replace":
                        assert isinstance(kwargs["src_dir_fd"], int)
                        assert kwargs["src_dir_fd"] == kwargs["dst_dir_fd"]
                        assert Path(args[0]).name == args[0]
                    else:
                        assert isinstance(kwargs["dir_fd"], int)
            return original(path, *args, **kwargs)

        monkeypatch.setattr(os, operation, watched)
        if original in os.supports_dir_fd:
            monkeypatch.setattr(os, "supports_dir_fd", os.supports_dir_fd | {watched})

    def replace(src, dst, **kwargs):
        if fail_replace and dst == "scope.md":
            raise OSError("injected replacement failure")
        return real_replace(src, dst, **kwargs)

    monkeypatch.setattr(os, "replace", replace)
    operations = {"open", "stat", "mkdir", "scandir", "replace", "unlink"}
    for operation in operations:
        observe(operation)

    request = {"name": "scope", "text": "First note"}
    check(vault, request)
    assert not {operation for operation, _ in events} & {"mkdir", "replace", "unlink"}
    saved = apply(vault, request)
    fail_replace = True
    events.clear()
    with pytest.raises(ToolError):
        apply(vault, dict(request, text="Second note", revision=saved["revision"]))
    assert any(operation == "unlink" and path.startswith(".write-") for operation, path in events)
    fail_replace = False
    reconcile(vault, "", "scope")
    forgotten = apply(vault, {"name": "scope", "operation": "forget", "revision": saved["revision"]})
    apply(vault, {"name": "scope", "operation": "undo", "revision": forgotten["revision"]})
    assert operations - {"mkdir"} <= {operation for operation, _ in events}


def test_hand_edited_unpaired_surrogate_is_unreadable_and_cannot_break_index(tmp_path):
    vault = _vault(tmp_path)
    saved = apply(vault, {"name": "hand-edited", "description": "Original description", "text": "First note"})
    note = vault.root / saved["path"]
    note.write_bytes(note.read_bytes().replace(b"Original description", b"\\ud800"))
    assert read_all(vault).unreadable == ["hand-edited.md"]
    saved = apply(vault, {"name": "new-note", "text": "Second note"})
    assert saved["name"] in index(vault)


def test_archive_less_scope_refuses_case_alias_without_creating_archive(tmp_path):
    vault = _vault(tmp_path)
    memory = vault.root / folder("")
    memory.mkdir(parents=True)
    (memory / "Alias.MD").write_bytes(b"hand edited")
    with pytest.raises(ToolError):
        apply(vault, {"name": "alias", "text": "Would collide"})
    assert {path.name: path.read_bytes() for path in memory.iterdir()} == {"Alias.MD": b"hand edited"}
