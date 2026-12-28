"""Register repositories and create isolated Git worktrees under the project lock."""
from contextlib import contextmanager
from pathlib import Path

from .process import checked
from .remote_config import is_remote
from .storage import Blocked, Store, digest, ident, local_lock


def git(root: Path, *args: str, timeout=60):
    return checked(["git", "-C", str(root), *args], timeout=timeout).strip()


def register_project(store: Store, project: str, directory: str):
    key = ident(project)
    path = Path(directory).expanduser().resolve(strict=True)
    if not path.is_dir() or Path(git(path, "rev-parse", "--show-toplevel")).resolve() != path:
        raise Blocked("Register the root of an existing Git repository")
    rec = {"id": key, "path": str(path), "head": git(path, "rev-parse", "HEAD")}
    with store.transaction("projects"):
        old = store.get("projects", key)
        if old and old["path"] != rec["path"]:
            raise Blocked("Project path already registered")
        store.put("projects", key, rec)
    return rec


def worktree_key(project: str, task_id: str) -> str:
    return "w-" + digest([ident(project), ident(task_id)])[:40]


def prepare_worktree(store: Store, project: str, task_id: str):
    project, task_id = ident(project), ident(task_id)
    rec = store.get("projects", project)
    if not rec:
        raise Blocked("Register the repository first")
    repo = Path(rec["path"]).resolve(strict=True)
    key = worktree_key(project, task_id)
    branch = "amazonia/" + key
    path = store.root / "worktrees" / key
    with store.transaction("git-" + digest(project)[:24], wait=15):
        old = store.get("worktrees", key)
        if old:
            if not path.is_dir():
                raise Blocked("Missing recorded worktree; reconcile")
            if git(path, "symbolic-ref", "--short", "HEAD") != branch:
                raise Blocked("Worktree branch changed; reconcile")
            return old
        if path.exists():
            raise Blocked("Unregistered worktree path; reconcile")
        path.parent.mkdir(parents=True, exist_ok=True)
        base = git(repo, "rev-parse", "HEAD")
        git(repo, "worktree", "add", "-b", branch, str(path), base)
        record = {"id": key, "project": project, "path": str(path),
                  "branch": branch, "base": base}
        store.put("worktrees", key, record)
        return record

@contextmanager
def work_lock(store, name):
    """Home leases die with the owner. Shared Remote roots keep scheduler locks."""
    if is_remote(store):
        with store.transaction(name):
            yield
        return
    with local_lock(store.root / "local_work_locks" / (name + ".lock"), "Worktree is busy"):
        if (store.root / "locks" / name).exists():
            raise Blocked("Legacy worktree lock requires reconciliation")
        yield
